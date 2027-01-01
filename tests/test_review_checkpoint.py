from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from threading import Barrier, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import bson
from bson.errors import InvalidBSON
import mongomock
import pymongo
from pymongo.errors import AutoReconnect, DuplicateKeyError, OperationFailure, PyMongoError, WriteConcernError
from pymongo.read_concern import ReadConcern
from pymongo.read_preferences import ReadPreference
from pymongo.write_concern import WriteConcern

from core.review_checkpoint import CheckpointUnavailable, ReviewCheckpoint


VALID_KEY = "a" * 64
OTHER_KEY = "0123456789abcdef" * 4


def _valid_payload(**overrides):
    payload = {
        "comments": [
            {
                "file": "core/app.py",
                "line": 12,
                "comment": "Avoid mutating caller list in place.",
                "title": "In-place mutation",
                "severity": "high",
                "suggested_patch": "-items.sort()\n+items = sorted(items)",
            },
            {
                "file": "core/caller.py",
                "line": None,
                "comment": "Caller expects sorted return value.",
            },
        ],
        "status_code": 200,
        "finish_reason": "STOP",
        "model": "gemini-2.5-pro",
        "provider": "google",
        "latency_ms": 412.5,
        "success": True,
        "error": None,
        "timed_out": False,
        "usage": {
            "prompt_tokens": 1200,
            "completion_tokens": 140,
            "total_tokens": 1340,
        },
        "metadata": {
            "attempt": 1,
            "nested": {"tags": ["inline", "cross-file"]},
        },
    }
    payload.update(overrides)
    return payload


class _AtomicInsertCollection:
    """Thread-safe wrapper around mongomock Collection to emulate MongoDB unique _id atomicity."""

    def __init__(self, inner, lock=None):
        self._inner = inner
        self._lock = lock or Lock()

    @property
    def write_concern(self):
        return getattr(self._inner, "write_concern", None)

    def with_options(self, **kwargs):
        return _AtomicInsertCollection(self._inner.with_options(**kwargs), lock=self._lock)

    def insert_one(self, *args, **kwargs):
        with self._lock:
            return self._inner.insert_one(*args, **kwargs)

    def find_one(self, *args, **kwargs):
        with self._lock:
            return self._inner.find_one(*args, **kwargs)

    def update_one(self, *args, **kwargs):
        with self._lock:
            return self._inner.update_one(*args, **kwargs)

    def find_one_and_update(self, *args, **kwargs):
        with self._lock:
            return self._inner.find_one_and_update(*args, **kwargs)

    def delete_one(self, *args, **kwargs):
        with self._lock:
            return self._inner.delete_one(*args, **kwargs)


class ReviewCheckpointValidationTests(unittest.TestCase):
    def setUp(self):
        self.collection = mongomock.MongoClient().kodeks.review_checkpoints
        self.checkpoint = ReviewCheckpoint(self.collection)

    def test_invalid_storage_raises_checkpoint_unavailable(self):
        invalid_candidates = [
            None,
            "not-a-collection",
            123,
            {},
            SimpleNamespace(insert_one=lambda d: None),
            SimpleNamespace(
                insert_one=lambda d: None,
                find_one=lambda q: None,
                delete_one=lambda q: None,
            ),
        ]
        for candidate in invalid_candidates:
            with self.subTest(candidate=candidate), self.assertRaises(CheckpointUnavailable):
                ReviewCheckpoint(candidate)

    def test_rejects_client_and_database_objects_without_leaking_uris_or_credentials(self):
        pymongo_uri = "mongodb://user:pass@invalid:27017"
        mongo_client = mongomock.MongoClient()
        pymongo_client = pymongo.MongoClient(pymongo_uri, serverSelectionTimeoutMS=50)
        self.addCleanup(pymongo_client.close)

        candidates = [
            ("mongomock_client", mongo_client),
            ("mongomock_database", mongo_client.kodeks),
            ("pymongo_client", pymongo_client),
            ("pymongo_database", pymongo_client.kodeks),
            (
                "duck_typed_collection_attrs",
                SimpleNamespace(
                    insert_one=mongo_client.kodeks.insert_one,
                    find_one=mongo_client.kodeks.find_one,
                    update_one=mongo_client.kodeks.update_one,
                    delete_one=mongo_client.kodeks.delete_one,
                ),
            ),
        ]
        with patch("logging.Logger._log") as log_spy:
            for label, candidate in candidates:
                with self.subTest(candidate=label):
                    with self.assertRaises(CheckpointUnavailable) as ctx:
                        ReviewCheckpoint(candidate)
                    msg = str(ctx.exception)
                    self.assertNotIn("user", msg)
                    self.assertNotIn("pass", msg)
                    self.assertNotIn("invalid:27017", msg)
                    self.assertNotIn("mongodb://", msg)
                    self.assertNotIn(pymongo_uri, msg)
                    self.assertIsNone(ctx.exception.__cause__)
            log_spy.assert_not_called()

        # MagicMock and real PyMongo Collection remain accepted.
        self.assertIsNotNone(ReviewCheckpoint(MagicMock()))
        self.assertIsNotNone(ReviewCheckpoint(pymongo_client.kodeks.review_checkpoints))

    def test_configures_majority_write_concern_and_primary_majority_read_options(self):
        calls = []

        class SpyCollection:
            def __init__(self, write_concern=None):
                if write_concern is not None:
                    self.write_concern = write_concern

            def with_options(self, **kwargs):
                calls.append(kwargs)
                return self

            def insert_one(self, doc):
                return SimpleNamespace(acknowledged=True)

            def find_one(self, query):
                return None

            def update_one(self, filt, update):
                return SimpleNamespace(matched_count=1, acknowledged=True)

            def delete_one(self, filt):
                return SimpleNamespace(deleted_count=1, acknowledged=True)

        cp = ReviewCheckpoint(SpyCollection())
        self.assertEqual(
            calls,
            [
                {"write_concern": WriteConcern(w="majority")},
                {
                    "read_preference": ReadPreference.PRIMARY,
                    "read_concern": ReadConcern("majority"),
                },
            ],
        )
        self.assertIsNone(cp.load(VALID_KEY))

        calls.clear()
        cp_with_opts = ReviewCheckpoint(
            SpyCollection(write_concern=WriteConcern(w=1, wtimeout=2500, j=True))
        )
        self.assertEqual(
            calls,
            [
                {"write_concern": WriteConcern(w="majority", wtimeout=2500, j=True)},
                {
                    "read_preference": ReadPreference.PRIMARY,
                    "read_concern": ReadConcern("majority"),
                },
            ],
        )
        self.assertIsNone(cp_with_opts.load(VALID_KEY))

        calls.clear()
        ReviewCheckpoint(SpyCollection(write_concern=WriteConcern(w=1, j=False)))
        self.assertEqual(
            calls[0],
            {"write_concern": WriteConcern(w="majority", j=False)},
        )

        # Also verify against a real mongomock collection with pre-configured options.
        configured_col = self.collection.with_options(
            write_concern=WriteConcern(w=1, wtimeout=1500, j=True)
        )
        mock_cp = ReviewCheckpoint(configured_col)
        self.assertEqual(
            mock_cp._write.write_concern,
            WriteConcern(w="majority", wtimeout=1500, j=True),
        )
        self.assertEqual(mock_cp._read.read_preference, ReadPreference.PRIMARY)
        self.assertEqual(mock_cp._read.read_concern, ReadConcern("majority"))

    def test_with_options_errors_in_init_raise_checkpoint_unavailable(self):
        for exc in (
            PyMongoError("option error"),
            InvalidBSON("bad bson"),
            TypeError("unsupported read_concern"),
            AttributeError("missing attr"),
            NotImplementedError("unsupported with_options"),
        ):
            with self.subTest(exc=type(exc).__name__):
                col = SimpleNamespace(
                    with_options=lambda **kwargs: (_ for _ in ()).throw(exc),
                    insert_one=lambda d: None,
                    find_one=lambda q: None,
                    update_one=lambda f, u: None,
                    delete_one=lambda f: None,
                )
                with self.assertRaises(CheckpointUnavailable) as ctx:
                    ReviewCheckpoint(col)
                self.assertIsNone(ctx.exception.__cause__)

    def test_tolerates_minimal_mock_without_with_options_and_uses_find_one_and_update(self):
        store = {}

        class MinimalCollection:
            def insert_one(self, doc):
                if doc["_id"] in store:
                    raise DuplicateKeyError("dup")
                store[doc["_id"]] = dict(doc)

            def find_one(self, query):
                doc = store.get(query["_id"])
                if doc is None:
                    return None
                if "state" in query and doc.get("state") != query["state"]:
                    return None
                return dict(doc)

            def find_one_and_update(self, filt, update, return_document=None):
                doc = store.get(filt["_id"])
                if not doc or doc.get("state") != filt.get("state") or doc.get("owner") != filt.get("owner"):
                    return None
                doc.update(update["$set"])
                return dict(doc)

            def delete_one(self, filt):
                doc = store.get(filt["_id"])
                if doc and doc.get("state") == filt.get("state") and doc.get("owner") == filt.get("owner"):
                    del store[filt["_id"]]
                    return SimpleNamespace(deleted_count=1)
                return SimpleNamespace(deleted_count=0)

        cp = ReviewCheckpoint(MinimalCollection())
        owner = cp.acquire(VALID_KEY)
        self.assertIsInstance(owner, str)
        payload = _valid_payload()
        cp.save(VALID_KEY, owner, payload)
        self.assertEqual(cp.load(VALID_KEY)["model"], "gemini-2.5-pro")

        # Idempotent retry via find_one_and_update fallback succeeds for same owner + identical payload.
        cp.save(VALID_KEY, owner, _valid_payload())

        # Conflict on different payload or wrong owner raises CheckpointUnavailable.
        with self.assertRaises(CheckpointUnavailable):
            cp.save(VALID_KEY, owner, _valid_payload(model="gemini-2.5-flash"))
        with self.assertRaises(CheckpointUnavailable):
            cp.save(VALID_KEY, "wrong-owner", _valid_payload())
        with self.assertRaises(CheckpointUnavailable):
            cp.save(OTHER_KEY, owner, _valid_payload())
        self.assertEqual(cp.load(VALID_KEY), payload)

    def test_rejects_malformed_keys_with_value_error(self):
        bad_keys = [
            None,
            123,
            b"a" * 64,
            "",
            "a" * 63,
            "a" * 65,
            "A" * 64,
            ("a" * 63) + "g",
            ("a" * 63) + " ",
            ("a" * 64) + "\n",
            " " + ("a" * 64),
        ]
        for bad_key in bad_keys:
            with self.subTest(key=bad_key):
                with self.assertRaises(ValueError):
                    self.checkpoint.load(bad_key)
                with self.assertRaises(ValueError):
                    self.checkpoint.acquire(bad_key)
                with self.assertRaises(ValueError):
                    self.checkpoint.save(bad_key, "owner-1", _valid_payload())
                with self.assertRaises(ValueError):
                    self.checkpoint.release(bad_key, "owner-1")

    def test_rejects_invalid_owners_with_value_error(self):
        bad_owners = [
            None,
            123,
            b"owner",
            "",
            " ",
            "owner 1",
            " owner",
            "owner\n",
            "owner\t",
            "owner\x00",
            "owner\x1b",
            "x" * 129,
        ]
        for bad_owner in bad_owners:
            with self.subTest(owner=bad_owner):
                with self.assertRaises(ValueError):
                    self.checkpoint.save(VALID_KEY, bad_owner, _valid_payload())
                with self.assertRaises(ValueError):
                    self.checkpoint.release(VALID_KEY, bad_owner)

    def test_accepts_bounded_printable_owner(self):
        owner = "x" * 128
        self.collection.insert_one(
            {
                "_id": VALID_KEY,
                "state": "running",
                "owner": owner,
                "created_at": datetime.now(timezone.utc),
                "updated_at": datetime.now(timezone.utc),
            }
        )
        self.checkpoint.save(VALID_KEY, owner, _valid_payload())
        self.assertEqual(self.checkpoint.load(VALID_KEY)["status_code"], 200)


class ReviewCheckpointLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.collection = self.client.kodeks.review_checkpoints
        self.checkpoint = ReviewCheckpoint(self.collection)

    def test_no_ttl_index_created(self):
        indexes = self.collection.index_information()
        for info in indexes.values():
            self.assertNotIn("expireAfterSeconds", info)

    def test_duplicate_acquire_claims_return_none(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        self.assertIsInstance(owner, str)
        self.assertGreaterEqual(len(owner), 16)
        self.assertIsNone(self.checkpoint.acquire(VALID_KEY))
        self.assertIsNone(self.checkpoint.load(VALID_KEY))

        self.checkpoint.save(VALID_KEY, owner, _valid_payload())
        self.assertIsNone(self.checkpoint.acquire(VALID_KEY))

    def test_concurrent_acquire_allows_strictly_one_winner(self):
        atomic_col = _AtomicInsertCollection(self.collection)
        workers = 12
        barrier = Barrier(workers)
        write_locks = []
        read_locks = []

        def worker(_idx):
            cp = ReviewCheckpoint(atomic_col)
            write_locks.append(cp._write._lock)
            read_locks.append(cp._read._lock)
            barrier.wait(timeout=5)
            return cp.acquire(VALID_KEY)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(worker, range(workers)))

        self.assertTrue(all(lock is atomic_col._lock for lock in write_locks))
        self.assertTrue(all(lock is atomic_col._lock for lock in read_locks))
        winners = [res for res in results if res is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(results.count(None), workers - 1)
        self.assertEqual(self.collection.count_documents({"_id": VALID_KEY}), 1)

    def test_ownership_enforced_on_save_and_release(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        self.assertIsNotNone(owner)
        wrong_owner = "wrong-owner-token"

        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.save(VALID_KEY, wrong_owner, _valid_payload())
        self.assertEqual(self.collection.find_one({"_id": VALID_KEY})["state"], "running")

        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.release(VALID_KEY, wrong_owner)
        self.assertEqual(self.collection.find_one({"_id": VALID_KEY})["owner"], owner)

        # Save by missing key fails closed.
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.save(OTHER_KEY, owner, _valid_payload())

        # Save with owning token succeeds, after which release cannot delete ready result.
        payload = _valid_payload()
        self.checkpoint.save(VALID_KEY, owner, payload)
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.release(VALID_KEY, owner)
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.release(VALID_KEY, wrong_owner)
        self.assertEqual(self.checkpoint.load(VALID_KEY), payload)

        # Releasing missing key also raises CheckpointUnavailable.
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.release(OTHER_KEY, owner)

    def test_idempotent_save_retry_semantics(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        payload = _valid_payload()
        self.checkpoint.save(VALID_KEY, owner, payload)

        # Same owner + identical data (even with reordered dict keys) succeeds idempotently.
        reordered = {
            "metadata": {"nested": {"tags": ["inline", "cross-file"]}, "attempt": 1},
            "usage": {"total_tokens": 1340, "completion_tokens": 140, "prompt_tokens": 1200},
            "timed_out": False,
            "error": None,
            "success": True,
            "latency_ms": 412.5,
            "provider": "google",
            "model": "gemini-2.5-pro",
            "finish_reason": "STOP",
            "status_code": 200,
            "comments": payload["comments"],
        }
        self.checkpoint.save(VALID_KEY, owner, reordered)
        self.assertEqual(self.checkpoint.load(VALID_KEY), payload)

        # Same owner + different data raises CheckpointUnavailable and preserves original.
        modified = _valid_payload(model="gemini-2.5-flash")
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.save(VALID_KEY, owner, modified)
        self.assertEqual(self.checkpoint.load(VALID_KEY), payload)

        # Different owner + identical data raises CheckpointUnavailable.
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.save(VALID_KEY, "other-owner", _valid_payload())

    def test_save_retry_after_ambiguous_server_commit_succeeds_idempotently(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        payload = _valid_payload()
        col_cls = type(self.collection)
        orig_update_one = col_cls.update_one

        def drop_reply_once(coll, filt, update, *args, **kwargs):
            orig_update_one(coll, filt, update, *args, **kwargs)
            raise AutoReconnect("dropped acknowledgement")

        with patch.object(col_cls, "update_one", autospec=True, side_effect=drop_reply_once):
            with self.assertRaises(CheckpointUnavailable):
                self.checkpoint.save(VALID_KEY, owner, payload)

        # Retry with same owner and same payload sees ready + matching owner + matching data_sha256.
        self.checkpoint.save(VALID_KEY, owner, _valid_payload())
        self.assertEqual(self.checkpoint.load(VALID_KEY), payload)

    def test_frozen_ready_reads_across_reconstructed_checkpoint_and_mutation_isolation(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        caller_payload = _valid_payload()
        self.checkpoint.save(VALID_KEY, owner, caller_payload)

        # Mutate caller dict after save.
        caller_payload["comments"][0]["comment"] = "MUTATED_BY_CALLER"
        caller_payload["comments"].append({"file": "x.py", "line": 1, "comment": "extra"})
        caller_payload["metadata"]["nested"]["tags"].append("mutated")

        fresh_checkpoint = ReviewCheckpoint(self.client.kodeks.review_checkpoints)
        loaded_first = fresh_checkpoint.load(VALID_KEY)
        self.assertEqual(loaded_first, _valid_payload())

        # Mutate returned dict from load.
        loaded_first["comments"][0]["comment"] = "MUTATED_AFTER_LOAD"
        loaded_first["metadata"]["nested"]["tags"].clear()

        loaded_second = fresh_checkpoint.load(VALID_KEY)
        self.assertEqual(loaded_second, _valid_payload())
        self.assertIsNone(fresh_checkpoint.acquire(VALID_KEY))

    def test_interrupted_inflight_running_record_fails_closed_after_restart(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        self.assertIsNotNone(owner)
        # Backdate timestamps to simulate a stale process that crashed hours ago post-provider/pre-save.
        stale_time = datetime.now(timezone.utc) - timedelta(hours=12)
        self.collection.update_one(
            {"_id": VALID_KEY},
            {"$set": {"created_at": stale_time, "updated_at": stale_time}},
        )

        restarted_checkpoint = ReviewCheckpoint(self.client.kodeks.review_checkpoints)
        self.assertIsNone(restarted_checkpoint.load(VALID_KEY))
        self.assertIsNone(restarted_checkpoint.acquire(VALID_KEY))
        doc = self.collection.find_one({"_id": VALID_KEY})
        self.assertEqual(doc["state"], "running")
        self.assertEqual(doc["owner"], owner)

    def test_release_on_known_failed_attempt_permits_fresh_acquire_and_save(self):
        owner1 = self.checkpoint.acquire(VALID_KEY)
        self.checkpoint.release(VALID_KEY, owner1)
        self.assertIsNone(self.checkpoint.load(VALID_KEY))

        owner2 = self.checkpoint.acquire(VALID_KEY)
        self.assertIsNotNone(owner2)
        self.assertNotEqual(owner1, owner2)

        # Old owner cannot save once released/re-acquired.
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.save(VALID_KEY, owner1, _valid_payload())

        payload = _valid_payload(model="gemini-2.5-pro")
        self.checkpoint.save(VALID_KEY, owner2, payload)
        self.assertEqual(self.checkpoint.load(VALID_KEY), payload)

    def test_empty_comments_and_zero_line_roundtrip(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        clean_payload = {"comments": [], "success": True, "status_code": 200}
        self.checkpoint.save(VALID_KEY, owner, clean_payload)
        self.assertEqual(self.checkpoint.load(VALID_KEY), clean_payload)

        owner2 = self.checkpoint.acquire(OTHER_KEY)
        zero_line = {"comments": [{"file": "caller.py", "line": 0, "comment": "Cross-file breakage"}]}
        self.checkpoint.save(OTHER_KEY, owner2, zero_line)
        self.assertEqual(self.checkpoint.load(OTHER_KEY), zero_line)


class ReviewCheckpointFailureAndPayloadTests(unittest.TestCase):
    def setUp(self):
        self.collection = mongomock.MongoClient().kodeks.review_checkpoints
        self.checkpoint = ReviewCheckpoint(self.collection)

    def test_pymongo_errors_translate_to_checkpoint_unavailable_without_leaking_secrets_or_contents(self):
        secret_uri = "mongodb+srv://admin:super-secret-password@cluster.example.com/kodeks?token=xyz"
        col_cls = type(self.collection)

        for exc in (
            PyMongoError(f"generic error on {secret_uri}"),
            AutoReconnect(f"connection failed to {secret_uri}"),
            OperationFailure(f"auth failed on {secret_uri}"),
            WriteConcernError(f"majority failed on {secret_uri}"),
            InvalidBSON(f"corrupted bson on {secret_uri}"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with patch("logging.Logger._log") as log_spy:
                    with patch.object(col_cls, "find_one", side_effect=exc):
                        with self.assertRaises(CheckpointUnavailable) as ctx:
                            self.checkpoint.load(VALID_KEY)
                        self.assertNotIn("super-secret-password", str(ctx.exception))
                        self.assertNotIn(secret_uri, str(ctx.exception))
                        self.assertIsNone(ctx.exception.__cause__)

                    with patch.object(col_cls, "insert_one", side_effect=exc):
                        with self.assertRaises(CheckpointUnavailable) as ctx:
                            self.checkpoint.acquire(VALID_KEY)
                        self.assertNotIn("super-secret-password", str(ctx.exception))
                        self.assertIsNone(ctx.exception.__cause__)

                    owner = "owner-1"
                    with patch.object(col_cls, "update_one", side_effect=exc):
                        with self.assertRaises(CheckpointUnavailable) as ctx:
                            self.checkpoint.save(VALID_KEY, owner, _valid_payload())
                        self.assertNotIn("super-secret-password", str(ctx.exception))
                        self.assertIsNone(ctx.exception.__cause__)

                    with patch.object(col_cls, "delete_one", side_effect=exc):
                        with self.assertRaises(CheckpointUnavailable) as ctx:
                            self.checkpoint.release(VALID_KEY, owner)
                        self.assertNotIn("super-secret-password", str(ctx.exception))
                        self.assertIsNone(ctx.exception.__cause__)

                    log_spy.assert_not_called()

    def test_unacknowledged_writes_raise_checkpoint_unavailable(self):
        col_cls = type(self.collection)
        unack_insert = SimpleNamespace(acknowledged=False)
        unack_update = SimpleNamespace(acknowledged=False, matched_count=0)
        unack_delete = SimpleNamespace(acknowledged=False, deleted_count=0)

        with patch.object(col_cls, "insert_one", return_value=unack_insert):
            with self.assertRaises(CheckpointUnavailable):
                self.checkpoint.acquire(VALID_KEY)

        owner = "owner-1"
        with patch.object(col_cls, "update_one", return_value=unack_update):
            with self.assertRaises(CheckpointUnavailable):
                self.checkpoint.save(VALID_KEY, owner, _valid_payload())

        with patch.object(col_cls, "delete_one", return_value=unack_delete):
            with self.assertRaises(CheckpointUnavailable):
                self.checkpoint.release(VALID_KEY, owner)

    def test_save_fallback_find_one_pymongo_error_raises_checkpoint_unavailable(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        col_cls = type(self.collection)
        secret_uri = "mongodb+srv://admin:super-secret-password@cluster.example.com/kodeks"

        with patch.object(
            col_cls,
            "update_one",
            return_value=SimpleNamespace(acknowledged=True, matched_count=0),
        ):
            with patch.object(
                col_cls,
                "find_one",
                side_effect=PyMongoError(f"read failed on {secret_uri}"),
            ):
                with self.assertRaises(CheckpointUnavailable) as ctx:
                    self.checkpoint.save(VALID_KEY, owner, _valid_payload())
                self.assertNotIn("super-secret-password", str(ctx.exception))
                self.assertIsNone(ctx.exception.__cause__)

    def test_corrupted_ready_document_raises_checkpoint_unavailable(self):
        self.collection.insert_one({"_id": VALID_KEY, "state": "ready", "data": "corrupted"})
        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.load(VALID_KEY)

    def test_rejects_missing_comments_and_invalid_comment_shapes(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        invalid_payloads = [
            "not-a-dict",
            [],
            {},
            {"comments": "not-a-list"},
            {"comments": ["not-a-dict"]},
            {"comments": [{}]},
            {"comments": [{"file": "a.py", "line": 1}]},
            {"comments": [{"file": "", "line": 1, "comment": "ok"}]},
            {"comments": [{"file": "   ", "line": 1, "comment": "ok"}]},
            {"comments": [{"file": 123, "line": 1, "comment": "ok"}]},
            {"comments": [{"file": "a.py", "line": True, "comment": "ok"}]},
            {"comments": [{"file": "a.py", "line": -1, "comment": "ok"}]},
            {"comments": [{"file": "a.py", "line": 1.5, "comment": "ok"}]},
            {"comments": [{"file": "a.py", "line": 1, "comment": "   "}]},
            {"comments": [{"file": "a.py", "line": 1, "comment": 99}]},
            {"comments": [{"file": "a.py", "line": 1, "comment": "ok", "title": 123}]},
            {"comments": [{"file": "a.py", "line": 1, "comment": "ok", "severity": 5}]},
            {"comments": [{"file": "a.py", "line": 1, "comment": "ok", "suggested_patch": ["diff"]}]},
            {"comments": [{"file": "a.py", "line": 1, "comment": "ok", "extra": "nope"}]},
        ]
        for bad in invalid_payloads:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.checkpoint.save(VALID_KEY, owner, bad)

        # Running lock remains intact after validation rejections.
        self.assertEqual(self.collection.find_one({"_id": VALID_KEY})["state"], "running")

    def test_rejects_forbidden_keys_unknown_keys_and_mongo_operator_keys(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        forbidden_keys = [
            "prompt",
            "full_prompt",
            "raw_prompt",
            "raw_request",
            "request",
            "payload",
            "diff",
            "sot_context",
            "context",
            "headers",
            "api_key",
            "credentials",
            "secret",
            "token",
            "authorization",
            "raw_response",
            "url",
            "uri",
            "password",
            "API_KEY",
            "Authorization",
            "apiKey",
            "APIKey",
            "rawPrompt",
            "fullPrompt",
            "rawRequest",
            "rawResponse",
            "sotContext",
            "SOTContext",
            "github_token",
            "githubToken",
            "webhook_url",
            "webhookUrl",
            "webhookURL",
            "mongo_uri",
            "mongoUri",
            "mongoURI",
            "x-goog-api-key",
            "xGoogApiKey",
            "unknown_top_field",
        ]
        for key_name in forbidden_keys:
            with self.subTest(top_key=key_name), self.assertRaises(ValueError):
                self.checkpoint.save(VALID_KEY, owner, _valid_payload(**{key_name: "sensitive"}))
            if key_name != "unknown_top_field":
                with self.subTest(nested_key=key_name), self.assertRaises(ValueError):
                    self.checkpoint.save(
                        VALID_KEY,
                        owner,
                        _valid_payload(metadata={"nested": {key_name: "sensitive"}}),
                    )
                with self.subTest(usage_key=key_name), self.assertRaises(ValueError):
                    self.checkpoint.save(
                        VALID_KEY,
                        owner,
                        _valid_payload(usage={key_name: "sensitive"}),
                    )
                with self.subTest(nested_list_key=key_name), self.assertRaises(ValueError):
                    self.checkpoint.save(
                        VALID_KEY,
                        owner,
                        _valid_payload(metadata={"items": [{key_name: "sensitive"}]}),
                    )

        for mongo_key in ("$set", "$where", "dotted.key", "null\x00byte"):
            with self.subTest(mongo_key=mongo_key), self.assertRaises(ValueError):
                self.checkpoint.save(
                    VALID_KEY,
                    owner,
                    _valid_payload(metadata={mongo_key: "x"}),
                )

        # Validation error does not consume or alter the running lock.
        # Safe usage/metadata keys such as prompt_tokens / promptTokens remain accepted.
        safe_payload = _valid_payload(
            usage={"prompt_tokens": 100, "promptTokens": 100, "total_tokens": 120},
            metadata={"cache_key": "ck1", "request_count": 1},
        )
        self.checkpoint.save(VALID_KEY, owner, safe_payload)
        self.assertEqual(self.checkpoint.load(VALID_KEY), safe_payload)

    def test_rejects_non_bson_safe_types_and_deep_or_cyclic_nesting(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        bad_values = [
            {"latency_ms": float("nan")},
            {"latency_ms": float("inf")},
            {"latency_ms": float("-inf")},
            {"latency_ms": True},
            {"latency_ms": -1},
            {"status_code": True},
            {"status_code": 2**63},
            {"status_code": -(2**63) - 1},
            {"success": 1},
            {"timed_out": "false"},
            {"metadata": {"v": float("nan")}},
            {"metadata": {"v": float("inf")}},
            {"metadata": {"v": 2**63}},
            {"metadata": {"v": b"bytes"}},
            {"metadata": {"v": (1, 2)}},
            {"metadata": {"v": {1, 2}}},
            {"metadata": {"v": datetime.now(timezone.utc)}},
            {"metadata": {"v": object()}},
            {"metadata": {"v": "\ud800"}},
        ]
        for override in bad_values:
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.checkpoint.save(VALID_KEY, owner, _valid_payload(**override))

        # Deep nesting (> 16 levels) rejected.
        deep = {}
        cursor = deep
        for _ in range(18):
            cursor["child"] = {}
            cursor = cursor["child"]
        with self.assertRaises(ValueError):
            self.checkpoint.save(VALID_KEY, owner, _valid_payload(metadata=deep))

        # Cyclic reference rejected cleanly with ValueError.
        cyclic = {}
        cyclic["self"] = cyclic
        with self.assertRaises(ValueError):
            self.checkpoint.save(VALID_KEY, owner, _valid_payload(metadata=cyclic))

    def test_rejects_oversized_payload_at_256_kib_boundary(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        oversized = _valid_payload(
            comments=[{"file": "big.py", "line": 1, "comment": "x" * (256 * 1024)}]
        )
        with self.assertRaises(ValueError):
            self.checkpoint.save(VALID_KEY, owner, oversized)

        # Escaped UTF-8 JSON size >= 262144 must also be rejected even if raw string < 262144 bytes.
        json_expanded = _valid_payload(
            comments=[{"file": "big.py", "line": 1, "comment": "\n" * 140000}]
        )
        with self.assertRaises(ValueError):
            self.checkpoint.save(VALID_KEY, owner, json_expanded)

        # Find a comment length whose full BSON document is strictly < 262144 and verify boundary.
        base = _valid_payload(comments=[{"file": "big.py", "line": 1, "comment": "x"}])
        base_bson = len(
            bson.encode(
                {
                    "_id": VALID_KEY,
                    "state": "ready",
                    "owner": owner,
                    "created_at": datetime.now(timezone.utc),
                    "updated_at": datetime.now(timezone.utc),
                    "data": base,
                    "data_sha256": "0" * 64,
                }
            )
        )
        exact_comment_len = 262144 - base_bson + 1  # Replaces 1-byte "x" so BSON doc hits 262144 bytes.
        exact_limit = _valid_payload(
            comments=[{"file": "big.py", "line": 1, "comment": "x" * exact_comment_len}]
        )
        with self.assertRaises(ValueError):
            self.checkpoint.save(VALID_KEY, owner, exact_limit)

        just_under = _valid_payload(
            comments=[{"file": "big.py", "line": 1, "comment": "x" * (exact_comment_len - 1)}]
        )
        self.checkpoint.save(VALID_KEY, owner, just_under)
        self.assertEqual(
            len(self.checkpoint.load(VALID_KEY)["comments"][0]["comment"]),
            exact_comment_len - 1,
        )


class ReviewCheckpointSaveReadyTests(unittest.TestCase):
    def setUp(self):
        self.client = mongomock.MongoClient()
        self.collection = self.client.kodeks.review_checkpoints
        self.checkpoint = ReviewCheckpoint(self.collection)

    def test_save_ready_happy_path_persists_majority_and_isolates_mutations(self):
        write_concerns = []
        col_cls = type(self.collection)
        orig_insert_one = col_cls.insert_one

        def spy_insert_one(coll, doc, *args, **kwargs):
            write_concerns.append(coll.write_concern)
            return orig_insert_one(coll, doc, *args, **kwargs)

        caller_payload = _valid_payload()
        with patch.object(col_cls, "insert_one", autospec=True, side_effect=spy_insert_one):
            stored = self.checkpoint.save_ready(VALID_KEY, caller_payload)

        self.assertEqual(write_concerns, [WriteConcern(w="majority")])
        self.assertEqual(stored, _valid_payload())
        self.assertIsNot(stored, caller_payload)

        # Mutate caller payload and returned payload; DB and subsequent reads remain isolated.
        caller_payload["comments"][0]["comment"] = "MUTATED_CALLER"
        stored["comments"][0]["comment"] = "MUTATED_RETURN"
        stored["metadata"]["nested"]["tags"].append("extra")

        doc = self.collection.find_one({"_id": VALID_KEY})
        self.assertIsNotNone(doc)
        self.assertEqual(doc["state"], "ready")
        self.assertIsInstance(doc["owner"], str)
        self.assertGreaterEqual(len(doc["owner"]), 16)
        self.assertEqual(doc["data"], _valid_payload())
        canonical = json.dumps(
            _valid_payload(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        self.assertEqual(doc["data_sha256"], hashlib.sha256(canonical).hexdigest())

        restarted = ReviewCheckpoint(self.client.kodeks.review_checkpoints)
        self.assertEqual(restarted.load(VALID_KEY), _valid_payload())
        self.assertIsNone(restarted.acquire(VALID_KEY))

    def test_save_ready_rejects_invalid_keys_and_payloads_without_db_writes(self):
        col_cls = type(self.collection)
        with patch.object(col_cls, "insert_one", autospec=True) as insert_spy, patch.object(
            col_cls, "find_one", autospec=True
        ) as find_spy:
            for bad_key in ("", "A" * 64, "a" * 63, None, 123):
                with self.subTest(bad_key=bad_key), self.assertRaises(ValueError):
                    self.checkpoint.save_ready(bad_key, _valid_payload())  # type: ignore[arg-type]

            bad_payloads = [
                "not-a-dict",
                {},
                {"comments": [{"file": "", "line": 1, "comment": "ok"}]},
                _valid_payload(prompt="secret prompt"),
                _valid_payload(metadata={"apiKey": "secret"}),
                _valid_payload(metadata={"$set": 1}),
                _valid_payload(unknown_field="nope"),
                _valid_payload(latency_ms=float("nan")),
                _valid_payload(comments=[{"file": "big.py", "line": 1, "comment": "x" * (256 * 1024)}]),
                # JSON bytes < 262144, but full BSON document with wrapper fields >= 262144.
                _valid_payload(comments=[{"file": "big.py", "line": 1, "comment": "x" * (262144 - 300)}]),
            ]
            for bad_payload in bad_payloads:
                with self.subTest(bad_payload=type(bad_payload).__name__), self.assertRaises(ValueError):
                    self.checkpoint.save_ready(VALID_KEY, bad_payload)  # type: ignore[arg-type]

            insert_spy.assert_not_called()
            find_spy.assert_not_called()
        self.assertEqual(self.collection.count_documents({}), 0)

    def test_save_ready_competing_writes_return_first_winner_content(self):
        first_payload = _valid_payload(
            model="winner-model",
            comments=[{"file": "unicode.py", "line": 7, "comment": "Check café UTF-8 handling."}],
        )
        second_payload = _valid_payload(
            model="loser-model",
            comments=[{"file": "other.py", "line": 99, "comment": "Loser comment should not overwrite."}],
        )

        res1 = self.checkpoint.save_ready(VALID_KEY, first_payload)
        res2 = self.checkpoint.save_ready(VALID_KEY, second_payload)

        self.assertEqual(res1, first_payload)
        self.assertEqual(res2, first_payload)
        res2["comments"][0]["comment"] = "MUTATED_BY_LOSER"
        self.assertEqual(self.checkpoint.load(VALID_KEY), first_payload)

        # Concurrent racing save_ready writers across threads return identical first-winner result.
        atomic_col = _AtomicInsertCollection(self.client.kodeks.review_checkpoints_concurrent)
        workers = 10
        barrier = Barrier(workers)

        def worker(idx: int):
            cp = ReviewCheckpoint(atomic_col)
            payload = _valid_payload(
                model=f"model-{idx}",
                comments=[{"file": "race.py", "line": idx + 1, "comment": f"Worker {idx} result"}],
            )
            barrier.wait(timeout=5)
            return cp.save_ready(OTHER_KEY, payload)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(worker, range(workers)))

        winner = results[0]
        self.assertTrue(all(r == winner for r in results))
        self.assertEqual(
            self.client.kodeks.review_checkpoints_concurrent.count_documents({"_id": OTHER_KEY}),
            1,
        )
        self.assertEqual(ReviewCheckpoint(atomic_col).load(OTHER_KEY), winner)

    def test_save_ready_refuses_running_lock_and_leaves_it_intact(self):
        owner = self.checkpoint.acquire(VALID_KEY)
        self.assertIsNotNone(owner)

        with self.assertRaises(CheckpointUnavailable):
            self.checkpoint.save_ready(VALID_KEY, _valid_payload(model="intruder"))

        doc = self.collection.find_one({"_id": VALID_KEY})
        self.assertEqual(doc["state"], "running")
        self.assertEqual(doc["owner"], owner)

        # Owning worker can still save normally and save_ready thereafter returns owner's winner data.
        owner_payload = _valid_payload(model="owner-saved")
        self.checkpoint.save(VALID_KEY, owner, owner_payload)
        self.assertEqual(self.checkpoint.save_ready(VALID_KEY, _valid_payload(model="late")), owner_payload)

    def test_save_ready_refuses_corrupt_or_missing_existing_record_on_conflict(self):
        def _canonical_sha(data: dict) -> str:
            raw = json.dumps(
                data,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
            return hashlib.sha256(raw).hexdigest()

        # Missing existing doc after DuplicateKeyError.
        class _DupThenMissing:
            def insert_one(self, doc):
                raise DuplicateKeyError("dup")
            def find_one(self, query):
                return None
            def update_one(self, filt, update):
                return SimpleNamespace(matched_count=0, acknowledged=True)
            def delete_one(self, filt):
                return SimpleNamespace(deleted_count=0, acknowledged=True)

        with self.assertRaises(CheckpointUnavailable):
            ReviewCheckpoint(_DupThenMissing()).save_ready(VALID_KEY, _valid_payload())

        # Corrupted / tampered existing documents in DB.
        bad_docs = [
            {"_id": VALID_KEY, "state": "failed", "data": _valid_payload(), "data_sha256": _canonical_sha(_valid_payload())},
            {"_id": VALID_KEY, "state": "ready", "data": "corrupted", "data_sha256": "0" * 64},
            {"_id": VALID_KEY, "state": "ready", "data": _valid_payload()},  # missing data_sha256
            {"_id": VALID_KEY, "state": "ready", "data": _valid_payload(), "data_sha256": "0" * 64},  # tampered hash
            {
                "_id": VALID_KEY,
                "state": "ready",
                "data": {"comments": [], "prompt": "leaked"},
                "data_sha256": _canonical_sha({"comments": [], "prompt": "leaked"}),
            },
        ]
        for idx, bad_doc in enumerate(bad_docs):
            with self.subTest(idx=idx):
                col = self.client.kodeks[f"corrupt_ready_{idx}"]
                col.insert_one(bad_doc)
                cp = ReviewCheckpoint(col)
                with self.assertRaises(CheckpointUnavailable):
                    cp.save_ready(VALID_KEY, _valid_payload())

    def test_save_ready_storage_errors_and_unack_raise_checkpoint_unavailable_without_leak(self):
        secret_uri = "mongodb+srv://admin:super-secret-password@cluster.example.com/kodeks?token=xyz"
        col_cls = type(self.collection)

        for exc in (
            PyMongoError(f"write failed on {secret_uri}"),
            AutoReconnect(f"dropped on {secret_uri}"),
            WriteConcernError(f"majority failed on {secret_uri}"),
            InvalidBSON(f"bad bson on {secret_uri}"),
        ):
            with self.subTest(exc=type(exc).__name__), patch("logging.Logger._log") as log_spy:
                with patch.object(col_cls, "insert_one", side_effect=exc):
                    with self.assertRaises(CheckpointUnavailable) as ctx:
                        self.checkpoint.save_ready(VALID_KEY, _valid_payload())
                    self.assertNotIn("super-secret-password", str(ctx.exception))
                    self.assertNotIn(secret_uri, str(ctx.exception))
                    self.assertIsNone(ctx.exception.__cause__)

                with patch.object(col_cls, "insert_one", side_effect=DuplicateKeyError("dup")), patch.object(
                    col_cls, "find_one", side_effect=exc
                ):
                    with self.assertRaises(CheckpointUnavailable) as ctx:
                        self.checkpoint.save_ready(VALID_KEY, _valid_payload())
                    self.assertNotIn("super-secret-password", str(ctx.exception))
                    self.assertNotIn(secret_uri, str(ctx.exception))
                    self.assertIsNone(ctx.exception.__cause__)

                log_spy.assert_not_called()

        with patch.object(col_cls, "insert_one", return_value=SimpleNamespace(acknowledged=False)):
            with self.assertRaises(CheckpointUnavailable):
                self.checkpoint.save_ready(VALID_KEY, _valid_payload())


if __name__ == "__main__":
    unittest.main()
