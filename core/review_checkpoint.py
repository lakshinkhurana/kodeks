"""Atomic majority-acknowledged MongoDB checkpoint for durable review inference.

Keyed by a caller-supplied 64-lowercase-hex identity hash. Orchestration derives
the canonical review/job/arm identity key; this store owns single-winner locking,
owner-fenced completion, strict payload sanitization, and fail-closed reads.

Document schema in MongoDB (`_id` is the 64-hex checkpoint key):
    - `_id`: str (64 lowercase hex chars)
    - `state`: `"running"` | `"ready"`
    - `owner`: str (opaque fencing token, `1..128` printable non-whitespace chars)
    - `created_at`: UTC datetime
    - `updated_at`: UTC datetime
    - `data`: dict (sanitized ready payload; present when `state == "ready"`)
    - `data_sha256`: str (SHA-256 hex of canonical UTF-8 JSON of `data`)

TTL / Retention vs. Fail-Closed Ambiguity Trade-off:
    This module intentionally creates NO `expireAfterSeconds` TTL index and NEVER
    re-acquires or auto-expires stale `"running"` records after a process restart
    or timeout. An interrupted post-provider/pre-save `"running"` window is
    inherently ambiguous: the external model request may have already executed
    or billed, while the response was lost before durable persistence. Stealing
    that lock automatically would risk duplicate generation. Therefore, stale
    `"running"` records fail closed (`load` returns `None`, `acquire` returns
    `None`) until an operator or explicit reconciliation workflow inspects and
    clears abandoned records out-of-band. Completed `"ready"` records likewise
    have no automatic TTL expiry so frozen results stay replayable across runs;
    long-term retention/pruning must be handled by external collection lifecycle
    policy rather than in-band expiry.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import re
from typing import Any
from uuid import uuid4

import bson
from bson.errors import BSONError
from pymongo import MongoClient, ReturnDocument
from pymongo.collection import Collection as PyMongoCollection
from pymongo.database import Database as PyMongoDatabase
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.read_preferences import ReadPreference
from pymongo.write_concern import WriteConcern

MAX_PAYLOAD_BYTES = 256 * 1024  # Strict upper bound: payload/doc must be < 262144 bytes.
MAX_NESTING_DEPTH = 16
MAX_OWNER_LENGTH = 128

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_KEY_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
_CAMEL_ACRONYM_RE = re.compile(r"([A-Z]+)([A-Z][a-z])", re.ASCII)
_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])", re.ASCII)
_MAJORITY_READ_CONCERN = ReadConcern("majority")

ALLOWED_TOP_LEVEL_KEYS = frozenset({
    "comments",
    "status_code",
    "finish_reason",
    "model",
    "provider",
    "latency_ms",
    "success",
    "error",
    "timed_out",
    "usage",
    "metadata",
})
REQUIRED_COMMENT_KEYS = frozenset({"file", "line", "comment"})
ALLOWED_COMMENT_KEYS = REQUIRED_COMMENT_KEYS | frozenset({
    "title",
    "severity",
    "suggested_patch",
})
FORBIDDEN_KEYS = frozenset({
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
})
_FORBIDDEN_EXTRA_KEYS = frozenset({
    "access_token",
    "auth_token",
    "refresh_token",
    "bearer_token",
    "id_token",
    "ai_agent_key",
    "x_goog_api_key",
})
_FORBIDDEN_SUFFIXES = (
    "_api_key",
    "_secret",
    "_password",
    "_authorization",
    "_credentials",
    "_credential",
    "_token",
    "_url",
    "_uri",
)


class CheckpointUnavailable(Exception):
    """Raised when checkpoint storage fails or ownership/state conflicts occur."""


def _validate_key(key: Any) -> str:
    if not isinstance(key, str) or _KEY_RE.fullmatch(key) is None:
        raise ValueError("Checkpoint key must be a 64-character lowercase hex string")
    return key


def _validate_owner(owner: Any) -> str:
    if (
        not isinstance(owner, str)
        or not (1 <= len(owner) <= MAX_OWNER_LENGTH)
        or not owner.isprintable()
        or any(ch.isspace() for ch in owner)
    ):
        raise ValueError("Checkpoint owner must be a bounded printable non-whitespace string")
    return owner


def _validate_utf8_str(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"Checkpoint field {field} must be a string")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"Checkpoint field {field} must be valid UTF-8") from None
    return str(value)


def _validate_int64(value: Any, field: str, *, non_negative: bool = False) -> int:
    # Reject bool explicitly because bool subclasses int in Python.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Checkpoint field {field} must be an integer")
    int_val = int(value)
    if int_val < _INT64_MIN or int_val > _INT64_MAX:
        raise ValueError(f"Checkpoint field {field} exceeds 64-bit signed integer range")
    if non_negative and int_val < 0:
        raise ValueError(f"Checkpoint field {field} must be non-negative")
    return int_val


def _validate_dict_key(key: Any) -> str:
    key_str = _validate_utf8_str(key, "dict key")
    if key_str.startswith("$") or "." in key_str or "\x00" in key_str:
        raise ValueError("Checkpoint dict key contains invalid MongoDB key characters")
    snake = _CAMEL_ACRONYM_RE.sub(r"\1_\2", key_str)
    snake = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", snake)
    normalized = snake.lower().replace("-", "_")
    if (
        normalized in FORBIDDEN_KEYS
        or normalized in _FORBIDDEN_EXTRA_KEYS
        or normalized.endswith(_FORBIDDEN_SUFFIXES)
    ):
        raise ValueError("Checkpoint payload contains a forbidden key")
    return key_str


def _validate_bson_value(value: Any, depth: int) -> Any:
    if depth > MAX_NESTING_DEPTH:
        raise ValueError("Checkpoint payload exceeds maximum nesting depth")
    if value is None:
        return None
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int):
        return _validate_int64(value, "value")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Checkpoint payload contains non-finite float")
        return float(value)
    if isinstance(value, str):
        return _validate_utf8_str(value, "value")
    if isinstance(value, list):
        return [_validate_bson_value(item, depth + 1) for item in value]
    if isinstance(value, dict):
        return {
            _validate_dict_key(k): _validate_bson_value(v, depth + 1)
            for k, v in value.items()
        }
    raise ValueError("Checkpoint payload contains unsupported non-BSON type")


def _sanitize_comment(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError("Checkpoint comment entry must be a dict")
    for k in item:
        _validate_utf8_str(k, "comment key")
    if not (REQUIRED_COMMENT_KEYS <= item.keys() <= ALLOWED_COMMENT_KEYS):
        raise ValueError("Checkpoint comment entry has missing or disallowed keys")

    file_path = _validate_utf8_str(item["file"], "comments[].file")
    if not file_path.strip():
        raise ValueError("Checkpoint comment file must be non-empty")

    raw_line = item["line"]
    line = None if raw_line is None else _validate_int64(raw_line, "comments[].line", non_negative=True)

    body = _validate_utf8_str(item["comment"], "comments[].comment")
    if not body.strip():
        raise ValueError("Checkpoint comment body must be non-empty")

    sanitized: dict[str, Any] = {
        "file": file_path,
        "line": line,
        "comment": body,
    }
    for opt_key in ("title", "severity", "suggested_patch"):
        if opt_key in item:
            opt_val = item[opt_key]
            sanitized[opt_key] = (
                None if opt_val is None else _validate_utf8_str(opt_val, f"comments[].{opt_key}")
            )
    return sanitized


def _sanitize_top_level_field(key: str, value: Any) -> Any:
    if key == "comments":
        if not isinstance(value, list):
            raise ValueError("Checkpoint field comments must be a list")
        return [_sanitize_comment(entry) for entry in value]
    if key == "status_code":
        return None if value is None else _validate_int64(value, key)
    if key in ("finish_reason", "model", "provider", "error"):
        return None if value is None else _validate_utf8_str(value, key)
    if key == "latency_ms":
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("Checkpoint field latency_ms must be numeric")
        if isinstance(value, int):
            return _validate_int64(value, key, non_negative=True)
        if isinstance(value, float):
            if not math.isfinite(value) or value < 0:
                raise ValueError("Checkpoint field latency_ms must be finite and non-negative")
            return float(value)
        raise ValueError("Checkpoint field latency_ms must be numeric")
    if key in ("success", "timed_out"):
        if value is None:
            return None
        if not isinstance(value, bool):
            raise ValueError(f"Checkpoint field {key} must be a boolean")
        return bool(value)
    if key in ("usage", "metadata"):
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError(f"Checkpoint field {key} must be a dict")
        return _validate_bson_value(value, depth=1)
    raise ValueError("Checkpoint payload contains disallowed top-level key")


def _sanitize_and_digest_payload(data: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(data, dict):
        raise ValueError("Checkpoint payload must be a dict")
    for raw_key in data:
        _validate_dict_key(raw_key)
    if "comments" not in data:
        raise ValueError("Checkpoint payload must include comments")
    if not (data.keys() <= ALLOWED_TOP_LEVEL_KEYS):
        raise ValueError("Checkpoint payload contains unknown top-level keys")

    sanitized = {k: _sanitize_top_level_field(k, v) for k, v in data.items()}
    try:
        canonical_json = json.dumps(
            sanitized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        json_bytes = canonical_json.encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise ValueError("Checkpoint payload is not JSON-serializable") from None
    if len(json_bytes) >= MAX_PAYLOAD_BYTES:
        raise ValueError("Checkpoint payload exceeds 256 KiB limit")

    return sanitized, hashlib.sha256(json_bytes).hexdigest()


def _prepare_save_payload(
    key: str,
    owner: str,
    data: Any,
    now: datetime,
) -> tuple[dict[str, Any], str]:
    sanitized, data_sha256 = _sanitize_and_digest_payload(data)
    doc_candidate = {
        "_id": key,
        "state": "ready",
        "owner": owner,
        "created_at": now,
        "updated_at": now,
        "data": copy.deepcopy(sanitized),
        "data_sha256": data_sha256,
    }
    try:
        encoded = bson.encode(doc_candidate)
    except (BSONError, ValueError, TypeError, OverflowError):
        raise ValueError("Checkpoint payload is not BSON-serializable") from None
    if len(encoded) >= MAX_PAYLOAD_BYTES:
        raise ValueError("Checkpoint document exceeds 256 KiB limit")

    return sanitized, data_sha256


_disallowed_container_types: list[type[Any]] = [PyMongoDatabase, MongoClient]
_collection_types: list[type[Any]] = [PyMongoCollection]

try:
    from pymongo.asynchronous.collection import AsyncCollection as PyMongoAsyncCollection
    from pymongo.asynchronous.database import AsyncDatabase as PyMongoAsyncDatabase
    from pymongo.asynchronous.mongo_client import AsyncMongoClient as PyMongoAsyncMongoClient
except ImportError:
    pass
else:
    _disallowed_container_types.extend((PyMongoAsyncDatabase, PyMongoAsyncMongoClient))
    _collection_types.append(PyMongoAsyncCollection)

try:
    from mongomock.collection import Collection as MongomockCollection
    from mongomock.database import Database as MongomockDatabase
    from mongomock.mongo_client import MongoClient as MongomockClient
except ImportError:
    pass
else:
    _disallowed_container_types.extend((MongomockDatabase, MongomockClient))
    _collection_types.append(MongomockCollection)

_DISALLOWED_CONTAINER_TYPES: tuple[type[Any], ...] = tuple(_disallowed_container_types)
_COLLECTION_TYPES: tuple[type[Any], ...] = tuple(_collection_types)
_NON_METHOD_TYPES: tuple[type[Any], ...] = _DISALLOWED_CONTAINER_TYPES + _COLLECTION_TYPES


def _is_callable_method(obj: Any, name: str) -> bool:
    attr = getattr(obj, name, None)
    return callable(attr) and not isinstance(attr, _NON_METHOD_TYPES)


def _has_required_methods(collection: Any) -> bool:
    if collection is None or isinstance(collection, _DISALLOWED_CONTAINER_TYPES):
        return False
    has_core = all(
        _is_callable_method(collection, method)
        for method in ("insert_one", "find_one", "delete_one")
    )
    has_update = _is_callable_method(collection, "update_one") or _is_callable_method(
        collection, "find_one_and_update"
    )
    return has_core and has_update


def _build_majority_write_concern(collection: Any) -> WriteConcern:
    existing_wc = getattr(collection, "write_concern", None)
    wc_doc = getattr(existing_wc, "document", None)
    if isinstance(wc_doc, dict):
        wtimeout = wc_doc.get("wtimeout")
        j = wc_doc.get("j")
    else:
        raw_wtimeout = getattr(existing_wc, "wtimeout", None)
        raw_j = getattr(existing_wc, "j", None)
        wtimeout = (
            raw_wtimeout
            if isinstance(raw_wtimeout, int) and not isinstance(raw_wtimeout, bool)
            else None
        )
        j = raw_j if isinstance(raw_j, bool) else None

    kwargs: dict[str, Any] = {"w": "majority"}
    if wtimeout is not None:
        kwargs["wtimeout"] = wtimeout
    if j is not None:
        kwargs["j"] = j
    return WriteConcern(**kwargs)


class ReviewCheckpoint:
    """Durable, owner-fenced MongoDB checkpoint store for review inference results."""

    def __init__(self, collection: Any) -> None:
        if not _has_required_methods(collection):
            raise CheckpointUnavailable("Invalid checkpoint storage")

        write_collection = collection
        read_collection = collection
        if _is_callable_method(collection, "with_options"):
            with_options = getattr(collection, "with_options")
            try:
                write_concern = _build_majority_write_concern(collection)
                write_collection = with_options(write_concern=write_concern)
                read_collection = with_options(
                    read_preference=ReadPreference.PRIMARY,
                    read_concern=_MAJORITY_READ_CONCERN,
                )
            except (PyMongoError, BSONError, TypeError, AttributeError, NotImplementedError):
                raise CheckpointUnavailable("Checkpoint storage unavailable") from None

        if (
            not _has_required_methods(write_collection)
            or isinstance(read_collection, _DISALLOWED_CONTAINER_TYPES)
            or not _is_callable_method(read_collection, "find_one")
        ):
            raise CheckpointUnavailable("Invalid checkpoint storage")

        self._write = write_collection
        self._read = read_collection

    def load(self, key: str) -> dict[str, Any] | None:
        """Return deep-copied ready checkpoint payload, or None when absent or running."""
        _validate_key(key)
        try:
            doc = self._read.find_one({"_id": key, "state": "ready"})
        except (PyMongoError, BSONError):
            raise CheckpointUnavailable("Checkpoint storage unavailable") from None

        if doc is None:
            return None
        if not isinstance(doc, dict):
            raise CheckpointUnavailable("Corrupted checkpoint record")
        if doc.get("state") != "ready":
            return None
        data = doc.get("data")
        if not isinstance(data, dict):
            raise CheckpointUnavailable("Corrupted checkpoint payload")
        return copy.deepcopy(data)

    def acquire(self, key: str) -> str | None:
        """Atomically claim a key for inference, returning owner token or None if held/ready."""
        _validate_key(key)
        owner = uuid4().hex
        now = datetime.now(timezone.utc)
        doc = {
            "_id": key,
            "state": "running",
            "owner": owner,
            "created_at": now,
            "updated_at": now,
        }
        try:
            result = self._write.insert_one(doc)
        except DuplicateKeyError:
            return None
        except (PyMongoError, BSONError):
            raise CheckpointUnavailable("Checkpoint storage unavailable") from None

        if getattr(result, "acknowledged", True) is False:
            raise CheckpointUnavailable("Checkpoint acquisition not acknowledged")
        return owner

    def save(self, key: str, owner: str, data: dict[str, Any]) -> None:
        """Persist sanitized payload atomically under owning lock, or raise CheckpointUnavailable."""
        _validate_key(key)
        _validate_owner(owner)
        now = datetime.now(timezone.utc)
        sanitized, data_sha256 = _prepare_save_payload(key, owner, data, now)

        filter_doc = {"_id": key, "state": "running", "owner": owner}
        update_doc = {
            "$set": {
                "state": "ready",
                "data": copy.deepcopy(sanitized),
                "data_sha256": data_sha256,
                "updated_at": now,
            }
        }
        try:
            if callable(getattr(self._write, "update_one", None)):
                result = self._write.update_one(filter_doc, update_doc)
                if getattr(result, "acknowledged", True) is False:
                    raise CheckpointUnavailable("Checkpoint write not acknowledged")
                matched = getattr(result, "matched_count", 0) == 1
            else:
                updated = self._write.find_one_and_update(
                    filter_doc,
                    update_doc,
                    return_document=ReturnDocument.AFTER,
                )
                matched = updated is not None

            if matched:
                return None

            existing = self._read.find_one({"_id": key})
        except (PyMongoError, BSONError):
            raise CheckpointUnavailable("Checkpoint storage unavailable") from None

        if (
            isinstance(existing, dict)
            and existing.get("state") == "ready"
            and existing.get("owner") == owner
            and existing.get("data_sha256") == data_sha256
        ):
            return None
        raise CheckpointUnavailable("Checkpoint conflict or stale owner")

    def save_ready(self, key: str, data: dict[str, Any]) -> dict[str, Any]:
        """Atomically persist an already-generated ready payload without a running lock.

        Intended strictly for ordinary review traffic after job lease checks and successful
        provider generation. On duplicate ready records, returns the first-winner payload;
        refuses running locks or corrupt existing records with CheckpointUnavailable.
        """
        _validate_key(key)
        owner = uuid4().hex
        now = datetime.now(timezone.utc)
        sanitized, data_sha256 = _prepare_save_payload(key, owner, data, now)
        doc = {
            "_id": key,
            "state": "ready",
            "owner": owner,
            "created_at": now,
            "updated_at": now,
            "data": copy.deepcopy(sanitized),
            "data_sha256": data_sha256,
        }
        try:
            result = self._write.insert_one(doc)
        except DuplicateKeyError:
            return self._read_ready_on_conflict(key)
        except (PyMongoError, BSONError):
            raise CheckpointUnavailable("Checkpoint storage unavailable") from None

        if getattr(result, "acknowledged", True) is False:
            raise CheckpointUnavailable("Checkpoint write not acknowledged")
        return copy.deepcopy(sanitized)

    def _read_ready_on_conflict(self, key: str) -> dict[str, Any]:
        try:
            existing = self._read.find_one({"_id": key})
        except (PyMongoError, BSONError):
            raise CheckpointUnavailable("Checkpoint storage unavailable") from None

        if not isinstance(existing, dict) or existing.get("_id") != key:
            raise CheckpointUnavailable("Corrupted or missing checkpoint record")
        if existing.get("state") != "ready":
            raise CheckpointUnavailable("Checkpoint conflict or running lock")
        existing_sha = existing.get("data_sha256")
        if not isinstance(existing_sha, str) or _KEY_RE.fullmatch(existing_sha) is None:
            raise CheckpointUnavailable("Corrupted checkpoint digest")
        try:
            sanitized_existing, computed_sha = _sanitize_and_digest_payload(existing.get("data"))
        except ValueError:
            raise CheckpointUnavailable("Corrupted checkpoint payload") from None
        if not hmac.compare_digest(computed_sha, existing_sha):
            raise CheckpointUnavailable("Checkpoint digest mismatch")
        return copy.deepcopy(sanitized_existing)

    def release(self, key: str, owner: str) -> None:
        """Clear a currently running lock owned by `owner` to allow retrying a known failure."""
        _validate_key(key)
        _validate_owner(owner)
        try:
            result = self._write.delete_one({"_id": key, "state": "running", "owner": owner})
        except (PyMongoError, BSONError):
            raise CheckpointUnavailable("Checkpoint storage unavailable") from None

        if getattr(result, "acknowledged", True) is False:
            raise CheckpointUnavailable("Checkpoint release not acknowledged")
        if getattr(result, "deleted_count", 0) != 1:
            raise CheckpointUnavailable("Checkpoint conflict or stale owner")
