"""Durable MongoDB-backed evaluation budget ledger for controlled benchmark runs."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from bson.errors import BSONError
from pymongo import MongoClient as PyMongoClient
from pymongo import ReadPreference, ReturnDocument, WriteConcern
from pymongo.collection import Collection as PyMongoCollection
from pymongo.database import Database as PyMongoDatabase
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.read_concern import ReadConcern

_REJECTED_DB_CLIENT_TYPES: list[type[Any]] = [PyMongoClient, PyMongoDatabase]
_COLLECTION_OBJECT_TYPES: list[type[Any]] = [PyMongoCollection]

try:
    from pymongo import AsyncMongoClient as _AsyncMongoClient
    from pymongo.asynchronous.collection import AsyncCollection as _AsyncCollection
    from pymongo.asynchronous.database import AsyncDatabase as _AsyncDatabase
except ImportError:  # pragma: no cover
    pass
else:
    _REJECTED_DB_CLIENT_TYPES.extend((_AsyncMongoClient, _AsyncDatabase, _AsyncCollection))

try:
    import mongomock as _mongomock
except ImportError:  # pragma: no cover
    pass
else:
    _REJECTED_DB_CLIENT_TYPES.extend((_mongomock.MongoClient, _mongomock.Database))
    _COLLECTION_OBJECT_TYPES.append(_mongomock.Collection)

_REJECTED_COLLECTION_TYPES = tuple(_REJECTED_DB_CLIENT_TYPES)
_PYMONGO_COLLECTION_TYPES = tuple(_COLLECTION_OBJECT_TYPES)
_COLLECTION_PROBE_ERRORS = (PyMongoError, BSONError, TypeError, ValueError, AttributeError, NotImplementedError)

MAX_SPEC_BYTES = 65536
_MAX_INT64 = (1 << 63) - 1
CASE_IDS = ("O01", "O02", "O03", "O04", "O05", "O06")
ARMS = ("kodeks", "diff_only")
TOTAL_CAP = 24

_CASE_ID_SET = frozenset(CASE_IDS)
_TOP_LEVEL_KEYS = frozenset({"id", "repository", "repository_id", "base_sha", "cases"})
_CASE_ENTRY_KEYS = frozenset({"head_sha", "diff_sha256"})
_ARM_CAPS = {"kodeks": 18, "diff_only": 6}
_CASE_ARM_CAPS = {"kodeks": 3, "diff_only": 1}

_ARM_PATHS = {
    "kodeks": "arms.kodeks",
    "diff_only": "arms.diff_only",
}
_CASE_ARM_PATHS = {
    ("O01", "kodeks"): "case_arms.O01.kodeks",
    ("O01", "diff_only"): "case_arms.O01.diff_only",
    ("O02", "kodeks"): "case_arms.O02.kodeks",
    ("O02", "diff_only"): "case_arms.O02.diff_only",
    ("O03", "kodeks"): "case_arms.O03.kodeks",
    ("O03", "diff_only"): "case_arms.O03.diff_only",
    ("O04", "kodeks"): "case_arms.O04.kodeks",
    ("O04", "diff_only"): "case_arms.O04.diff_only",
    ("O05", "kodeks"): "case_arms.O05.kodeks",
    ("O05", "diff_only"): "case_arms.O05.diff_only",
    ("O06", "kodeks"): "case_arms.O06.kodeks",
    ("O06", "diff_only"): "case_arms.O06.diff_only",
}

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$", re.ASCII)
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$", re.ASCII)
_SHA1_RE = re.compile(r"^[0-9a-fA-F]{40}$", re.ASCII)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$", re.ASCII)


class EvaluationBudgetDenied(Exception):
    """Raised when evaluation budget is exhausted or ledger invariants fail."""


class EvaluationBudgetUnavailable(EvaluationBudgetDenied):
    """Raised when evaluation budget storage or ledger state is unavailable or inconsistent."""


@dataclass(frozen=True)
class EvaluationCaseSpec:
    """Canonical specification for a single benchmark case."""

    head_sha: str
    diff_sha256: str


@dataclass(frozen=True)
class EvaluationSpec:
    """Validated, canonically fingerprinted evaluation run specification."""

    id: str
    repository: str
    repository_id: int
    base_sha: str
    cases: dict[str, EvaluationCaseSpec]
    fingerprint: str

    def __post_init__(self) -> None:
        _validate_spec_instance(self)

    @classmethod
    def parse(cls, raw: str) -> EvaluationSpec:
        """Parse and strictly validate a raw JSON evaluation specification."""
        if not isinstance(raw, str):
            raise ValueError("Evaluation spec must be a non-empty string without NUL bytes")
        if len(raw) > MAX_SPEC_BYTES:
            raise ValueError("Evaluation spec exceeds maximum allowed byte size")
        if not raw.strip() or "\x00" in raw:
            raise ValueError("Evaluation spec must be a non-empty string without NUL bytes")
        try:
            raw_bytes = raw.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Evaluation spec is not valid UTF-8") from None
        if len(raw_bytes) > MAX_SPEC_BYTES:
            raise ValueError("Evaluation spec exceeds maximum allowed byte size")

        try:
            parsed = json.loads(
                raw,
                object_pairs_hook=_reject_duplicate_keys,
                parse_constant=_reject_json_constant,
            )
        except ValueError:
            raise
        except RecursionError:
            raise ValueError("Evaluation spec JSON nesting exceeds limit") from None

        if not isinstance(parsed, dict) or set(parsed.keys()) != _TOP_LEVEL_KEYS:
            raise ValueError("Evaluation spec must be an object with exact top-level keys")

        spec_id, repository, repository_id, base_sha, cases = _validate_and_normalize_fields(
            parsed["id"],
            parsed["repository"],
            parsed["repository_id"],
            parsed["base_sha"],
            parsed["cases"],
        )
        fingerprint = _compute_fingerprint(spec_id, repository, repository_id, base_sha, cases)
        return cls(
            id=spec_id,
            repository=repository,
            repository_id=repository_id,
            base_sha=base_sha,
            cases=cases,
            fingerprint=fingerprint,
        )

    def case_id(self, head_sha: str) -> str | None:
        """Return the case ID ('O01'..'O06') matching a 40-hex head SHA, or None."""
        if not isinstance(head_sha, str) or _SHA1_RE.fullmatch(head_sha) is None:
            return None
        normalized = head_sha.lower()
        for cid, case in self.cases.items():
            if cid in _CASE_ID_SET and isinstance(case, EvaluationCaseSpec) and case.head_sha.lower() == normalized:
                return cid
        return None


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key in evaluation spec")
        obj[key] = value
    return obj


def _reject_json_constant(_value: str) -> Any:
    raise ValueError("Non-standard JSON constant is not allowed in evaluation spec")


def _validate_and_normalize_fields(
    spec_id: Any,
    repository: Any,
    repository_id: Any,
    base_sha: Any,
    cases_raw: Any,
    *,
    require_normalized: bool = False,
) -> tuple[str, str, int, str, dict[str, EvaluationCaseSpec]]:
    if (
        not isinstance(spec_id, str)
        or not (1 <= len(spec_id) <= 128)
        or _SAFE_ID_RE.fullmatch(spec_id) is None
        or ".." in spec_id
        or spec_id == "."
    ):
        raise ValueError("Invalid evaluation spec id")

    if (
        not isinstance(repository, str)
        or len(repository) > 256
        or _REPO_RE.fullmatch(repository) is None
    ):
        raise ValueError("Invalid evaluation spec repository")
    owner, repo_name = repository.split("/")
    if (
        not (1 <= len(owner) <= 128)
        or not (1 <= len(repo_name) <= 128)
        or owner in (".", "..")
        or repo_name in (".", "..")
    ):
        raise ValueError("Invalid evaluation spec repository path segment")
    normalized_repo = repository.lower()
    if require_normalized and repository != normalized_repo:
        raise ValueError("Evaluation spec repository must be lowercase")

    if (
        not isinstance(repository_id, int)
        or isinstance(repository_id, bool)
        or not (1 <= repository_id <= _MAX_INT64)
    ):
        raise ValueError("Invalid evaluation spec repository_id")

    if not isinstance(base_sha, str) or _SHA1_RE.fullmatch(base_sha) is None:
        raise ValueError("Invalid evaluation spec base_sha")
    normalized_base = base_sha.lower()
    if require_normalized and base_sha != normalized_base:
        raise ValueError("Evaluation spec base_sha must be lowercase")

    if not isinstance(cases_raw, dict) or set(cases_raw.keys()) != _CASE_ID_SET:
        raise ValueError("Evaluation spec cases must contain exact keys O01..O06")

    normalized_cases: dict[str, EvaluationCaseSpec] = {}
    seen_heads: set[str] = set()
    for cid in CASE_IDS:
        entry = cases_raw[cid]
        if isinstance(entry, EvaluationCaseSpec):
            head_raw = entry.head_sha
            diff_raw = entry.diff_sha256
        elif isinstance(entry, dict) and set(entry.keys()) == _CASE_ENTRY_KEYS:
            head_raw = entry["head_sha"]
            diff_raw = entry["diff_sha256"]
        else:
            raise ValueError("Invalid evaluation case specification")

        if not isinstance(head_raw, str) or _SHA1_RE.fullmatch(head_raw) is None:
            raise ValueError("Invalid evaluation case head_sha")
        if not isinstance(diff_raw, str) or _SHA256_RE.fullmatch(diff_raw) is None:
            raise ValueError("Invalid evaluation case diff_sha256")

        head_norm = head_raw.lower()
        diff_norm = diff_raw.lower()
        if require_normalized and (head_raw != head_norm or diff_raw != diff_norm):
            raise ValueError("Evaluation case SHAs must be lowercase")
        if head_norm in seen_heads:
            raise ValueError("Duplicate head_sha across evaluation cases")
        seen_heads.add(head_norm)
        normalized_cases[cid] = EvaluationCaseSpec(head_sha=head_norm, diff_sha256=diff_norm)

    return spec_id, normalized_repo, repository_id, normalized_base, normalized_cases


def _compute_fingerprint(
    spec_id: str,
    repository: str,
    repository_id: int,
    base_sha: str,
    cases: dict[str, EvaluationCaseSpec],
) -> str:
    payload = {
        "id": spec_id,
        "repository": repository,
        "repository_id": repository_id,
        "base_sha": base_sha,
        "cases": {
            cid: {
                "head_sha": cases[cid].head_sha,
                "diff_sha256": cases[cid].diff_sha256,
            }
            for cid in CASE_IDS
        },
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_spec_instance(spec: EvaluationSpec) -> tuple[str, str, int, str, dict[str, EvaluationCaseSpec]]:
    if not isinstance(spec.cases, dict) or any(
        not isinstance(v, EvaluationCaseSpec) for v in spec.cases.values()
    ):
        raise ValueError("Cases must map to EvaluationCaseSpec instances")
    spec_id, repo, repo_id, base_sha, cases = _validate_and_normalize_fields(
        spec.id,
        spec.repository,
        spec.repository_id,
        spec.base_sha,
        spec.cases,
        require_normalized=True,
    )
    if not isinstance(spec.fingerprint, str) or _SHA256_RE.fullmatch(spec.fingerprint) is None:
        raise ValueError("Invalid spec fingerprint")
    if spec.fingerprint != spec.fingerprint.lower():
        raise ValueError("Fingerprint must be lowercase")
    expected = _compute_fingerprint(spec_id, repo, repo_id, base_sha, cases)
    if not hmac.compare_digest(expected, spec.fingerprint):
        raise ValueError("Evaluation spec fingerprint mismatch")
    return spec_id, repo, repo_id, base_sha, cases


def _validate_spec(spec: Any) -> EvaluationSpec:
    """Verify an EvaluationSpec instance is intact, normalized, and matches its fingerprint."""
    if not isinstance(spec, EvaluationSpec):
        raise EvaluationBudgetDenied("Invalid evaluation spec")
    try:
        _validate_spec_instance(spec)
    except ValueError:
        raise EvaluationBudgetDenied("Invalid or tampered evaluation spec") from None
    return spec


def _is_nonneg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _validate_collection(collection: Any) -> None:
    if collection is None or isinstance(collection, _REJECTED_COLLECTION_TYPES):
        raise EvaluationBudgetUnavailable("Invalid evaluation ledger collection")
    for method in ("insert_one", "find_one", "find_one_and_update"):
        try:
            attr = getattr(collection, method, None)
            if not callable(attr) or isinstance(
                attr, _PYMONGO_COLLECTION_TYPES + _REJECTED_COLLECTION_TYPES
            ):
                raise EvaluationBudgetUnavailable("Invalid evaluation ledger collection")
            if (
                not getattr(type(attr), "__module__", "").startswith("unittest.mock")
                and (hasattr(attr, "database") or hasattr(attr, "full_name"))
            ):
                raise EvaluationBudgetUnavailable("Invalid evaluation ledger collection")
        except _COLLECTION_PROBE_ERRORS:
            raise EvaluationBudgetUnavailable("Invalid evaluation ledger collection") from None


def _configure_collection(collection: Any, **options: Any) -> Any:
    try:
        with_options = getattr(collection, "with_options", None)
    except _COLLECTION_PROBE_ERRORS:
        raise EvaluationBudgetUnavailable("Failed to configure evaluation ledger collection options") from None
    if not callable(with_options):
        return collection
    if getattr(type(collection), "__module__", "") == "unittest.mock" and "with_options" not in getattr(
        collection, "__dict__", {}
    ):
        return collection
    try:
        configured = with_options(**options)
    except _COLLECTION_PROBE_ERRORS:
        raise EvaluationBudgetUnavailable("Failed to configure evaluation ledger collection options") from None
    _validate_collection(configured)
    return configured


def _validate_ledger_doc(doc: Any, spec: EvaluationSpec) -> tuple[int, dict[str, int], dict[str, dict[str, int]], list[dict[str, str]]]:
    if not isinstance(doc, Mapping) or doc.get("_id") != spec.id:
        raise EvaluationBudgetUnavailable("Evaluation ledger document is invalid")

    doc_fp = doc.get("fingerprint")
    if not isinstance(doc_fp, str) or not hmac.compare_digest(doc_fp, spec.fingerprint):
        raise EvaluationBudgetUnavailable("Evaluation spec fingerprint mismatch")

    if "repository" in doc and doc["repository"] != spec.repository:
        raise EvaluationBudgetUnavailable("Evaluation ledger repository mismatch")
    if "repository_id" in doc:
        rid = doc["repository_id"]
        if not isinstance(rid, int) or isinstance(rid, bool) or rid != spec.repository_id:
            raise EvaluationBudgetUnavailable("Evaluation ledger repository_id mismatch")
    if "base_sha" in doc and doc["base_sha"] != spec.base_sha:
        raise EvaluationBudgetUnavailable("Evaluation ledger base_sha mismatch")

    total_raw = doc.get("total")
    if not _is_nonneg_int(total_raw) or int(total_raw) > TOTAL_CAP:
        raise EvaluationBudgetUnavailable("Evaluation ledger total counter corrupted")
    total = int(total_raw)

    arms_raw = doc.get("arms")
    if not isinstance(arms_raw, Mapping) or set(arms_raw.keys()) != set(ARMS):
        raise EvaluationBudgetUnavailable("Evaluation ledger arm counters corrupted")
    arms: dict[str, int] = {}
    for arm_name in ARMS:
        val = arms_raw.get(arm_name)
        if not _is_nonneg_int(val) or int(val) > _ARM_CAPS[arm_name]:
            raise EvaluationBudgetUnavailable("Evaluation ledger arm counter corrupted")
        arms[arm_name] = int(val)
    if arms["kodeks"] + arms["diff_only"] != total:
        raise EvaluationBudgetUnavailable("Evaluation ledger arm sum mismatch")

    case_arms_raw = doc.get("case_arms")
    if not isinstance(case_arms_raw, Mapping) or set(case_arms_raw.keys()) != _CASE_ID_SET:
        raise EvaluationBudgetUnavailable("Evaluation ledger case_arms corrupted")
    case_arms: dict[str, dict[str, int]] = {}
    for cid in CASE_IDS:
        per_case = case_arms_raw.get(cid)
        if not isinstance(per_case, Mapping) or set(per_case.keys()) != set(ARMS):
            raise EvaluationBudgetUnavailable("Evaluation ledger case_arms entry corrupted")
        case_arms[cid] = {}
        for arm_name in ARMS:
            val = per_case.get(arm_name)
            if not _is_nonneg_int(val) or int(val) > _CASE_ARM_CAPS[arm_name]:
                raise EvaluationBudgetUnavailable("Evaluation ledger case_arms counter corrupted")
            case_arms[cid][arm_name] = int(val)

    for arm_name in ARMS:
        if sum(case_arms[cid][arm_name] for cid in CASE_IDS) != arms[arm_name]:
            raise EvaluationBudgetUnavailable("Evaluation ledger case_arms sum mismatch")

    debits_raw = doc.get("debits")
    if not isinstance(debits_raw, list) or len(debits_raw) != total:
        raise EvaluationBudgetUnavailable("Evaluation ledger debits history corrupted")

    tally = {(cid, arm_name): 0 for cid in CASE_IDS for arm_name in ARMS}
    attempts: list[dict[str, str]] = []
    for entry in debits_raw:
        if not isinstance(entry, Mapping):
            raise EvaluationBudgetUnavailable("Evaluation ledger debit entry corrupted")
        cid = entry.get("case_id")
        arm_name = entry.get("arm")
        ts = entry.get("timestamp")
        if cid not in _CASE_ID_SET or arm_name not in _ARM_CAPS:
            raise EvaluationBudgetUnavailable("Evaluation ledger debit attribution corrupted")
        if not isinstance(ts, str) or not ts.strip() or ts != ts.strip():
            raise EvaluationBudgetUnavailable("Evaluation ledger debit timestamp corrupted")
        try:
            datetime.fromisoformat(ts)
        except ValueError:
            raise EvaluationBudgetUnavailable("Evaluation ledger debit timestamp corrupted") from None
        tally[(cid, arm_name)] += 1
        attempts.append({"case_id": cid, "arm": arm_name, "timestamp": ts})

    for cid in CASE_IDS:
        for arm_name in ARMS:
            if tally[(cid, arm_name)] != case_arms[cid][arm_name]:
                raise EvaluationBudgetUnavailable("Evaluation ledger debit tally mismatch")

    return total, arms, case_arms, attempts


def _build_snapshot(
    spec: EvaluationSpec,
    *,
    prepared: bool,
    total: int,
    arms: dict[str, int],
    case_arms: dict[str, dict[str, int]],
    attempts: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "id": spec.id,
        "repository": spec.repository,
        "repository_id": spec.repository_id,
        "base_sha": spec.base_sha,
        "fingerprint": spec.fingerprint,
        "prepared": prepared,
        "total": total,
        "limits": {
            "total": TOTAL_CAP,
            "arms": dict(_ARM_CAPS),
            "case_arms": dict(_CASE_ARM_CAPS),
        },
        "remaining": {
            "total": TOTAL_CAP - total,
            "arms": {arm_name: _ARM_CAPS[arm_name] - arms[arm_name] for arm_name in ARMS},
            "case_arms": {
                cid: {
                    arm_name: min(
                        TOTAL_CAP - total,
                        _ARM_CAPS[arm_name] - arms[arm_name],
                        _CASE_ARM_CAPS[arm_name] - case_arms[cid][arm_name],
                    )
                    for arm_name in ARMS
                }
                for cid in CASE_IDS
            },
        },
        "arms": {arm_name: arms[arm_name] for arm_name in ARMS},
        "case_arms": {
            cid: {arm_name: case_arms[cid][arm_name] for arm_name in ARMS}
            for cid in CASE_IDS
        },
        "attempts": [
            {
                "ordinal": idx,
                "case_id": item["case_id"],
                "arm": item["arm"],
                "timestamp": item["timestamp"],
            }
            for idx, item in enumerate(attempts, start=1)
        ],
    }


class EvaluationLedger:
    """Atomic single-document MongoDB budget ledger for evaluation runs."""

    def __init__(self, collection: Any, spec: EvaluationSpec) -> None:
        _validate_collection(collection)
        _validate_spec(spec)
        self._spec = spec
        self._write_collection = _configure_collection(
            collection, write_concern=WriteConcern(w="majority")
        )
        self._read_collection = _configure_collection(
            collection,
            read_preference=ReadPreference.PRIMARY,
            read_concern=ReadConcern("majority"),
        )

    @property
    def spec(self) -> EvaluationSpec:
        return self._spec

    def prepare(self) -> None:
        """Create the ledger document if absent; validate fingerprint and counters if present."""
        spec = _validate_spec(self._spec)
        doc = {
            "_id": spec.id,
            "fingerprint": spec.fingerprint,
            "repository": spec.repository,
            "repository_id": spec.repository_id,
            "base_sha": spec.base_sha,
            "total": 0,
            "arms": {"kodeks": 0, "diff_only": 0},
            "case_arms": {cid: {"kodeks": 0, "diff_only": 0} for cid in CASE_IDS},
            "debits": [],
            "created_at": datetime.now(timezone.utc),
        }
        try:
            self._write_collection.insert_one(doc)
            return
        except DuplicateKeyError:
            pass
        except (PyMongoError, BSONError):
            raise EvaluationBudgetUnavailable("Evaluation database write failed during prepare") from None

        try:
            existing = self._read_collection.find_one({"_id": spec.id})
        except (PyMongoError, BSONError):
            raise EvaluationBudgetUnavailable("Evaluation database read failed during prepare") from None

        if existing is None:
            raise EvaluationBudgetUnavailable("Evaluation ledger document missing after conflict")
        _validate_ledger_doc(existing, spec)

    def reserve(self, case_id: str, arm: str) -> int:
        """Atomically debit one attempt for (case_id, arm) and return its 1-based global ordinal."""
        spec = _validate_spec(self._spec)
        if not isinstance(case_id, str) or case_id not in _CASE_ID_SET:
            raise EvaluationBudgetDenied("Invalid evaluation case_id")
        if not isinstance(arm, str) or arm not in _ARM_CAPS:
            raise EvaluationBudgetDenied("Invalid evaluation arm")

        filter_doc: dict[str, Any] = {
            "_id": spec.id,
            "fingerprint": spec.fingerprint,
            "total": {"$type": "int", "$gte": 0, "$lt": TOTAL_CAP},
            "debits": {"$type": "array"},
        }
        for arm_name, arm_path in _ARM_PATHS.items():
            arm_cap = _ARM_CAPS[arm_name]
            filter_doc[arm_path] = {
                "$type": "int",
                "$gte": 0,
                "$lt": arm_cap if arm_name == arm else arm_cap + 1,
            }
        for (cid, arm_name), case_arm_path in _CASE_ARM_PATHS.items():
            case_cap = _CASE_ARM_CAPS[arm_name]
            filter_doc[case_arm_path] = {
                "$type": "int",
                "$gte": 0,
                "$lt": case_cap if (cid == case_id and arm_name == arm) else case_cap + 1,
            }

        arm_inc_path = _ARM_PATHS[arm]
        case_arm_inc_path = _CASE_ARM_PATHS[(case_id, arm)]
        debit_entry = {
            "case_id": case_id,
            "arm": arm,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        update_doc = {
            "$inc": {
                "total": 1,
                arm_inc_path: 1,
                case_arm_inc_path: 1,
            },
            "$push": {"debits": debit_entry},
        }

        try:
            updated = self._write_collection.find_one_and_update(
                filter_doc,
                update_doc,
                upsert=False,
                return_document=ReturnDocument.AFTER,
            )
        except (PyMongoError, BSONError):
            raise EvaluationBudgetUnavailable("Evaluation database write failed during reserve") from None

        if updated is None:
            try:
                doc = self._read_collection.find_one({"_id": spec.id})
            except (PyMongoError, BSONError):
                raise EvaluationBudgetUnavailable("Evaluation database read failed during reserve") from None
            if doc is None:
                raise EvaluationBudgetUnavailable("Evaluation ledger is not prepared")
            total, arms, case_arms, _ = _validate_ledger_doc(doc, spec)
            if (
                total >= TOTAL_CAP
                or arms[arm] >= _ARM_CAPS[arm]
                or case_arms[case_id][arm] >= _CASE_ARM_CAPS[arm]
            ):
                raise EvaluationBudgetDenied("Evaluation budget exhausted")
            raise EvaluationBudgetUnavailable("Evaluation ledger update failed with remaining capacity")

        total, _, _, _ = _validate_ledger_doc(updated, spec)
        return total

    def read(self) -> dict[str, Any]:
        """Return a sanitized, deepcopied usage snapshot for auditing."""
        spec = _validate_spec(self._spec)
        try:
            doc = self._read_collection.find_one({"_id": spec.id})
        except (PyMongoError, BSONError):
            raise EvaluationBudgetUnavailable("Evaluation database read failed") from None

        if doc is None:
            return _build_snapshot(
                spec,
                prepared=False,
                total=0,
                arms={"kodeks": 0, "diff_only": 0},
                case_arms={cid: {"kodeks": 0, "diff_only": 0} for cid in CASE_IDS},
                attempts=[],
            )

        total, arms, case_arms, attempts = _validate_ledger_doc(doc, spec)
        return _build_snapshot(
            spec,
            prepared=True,
            total=total,
            arms=arms,
            case_arms=case_arms,
            attempts=attempts,
        )
