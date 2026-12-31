"""Database connection and client lifecycle management for KODEKS NoSQL storage."""
from __future__ import annotations

import atexit
import logging
import os
from typing import Any

import pymongo
from pymongo.database import Database

logger = logging.getLogger(__name__)

_CLIENT: Any = None
_DB: Database | None = None


class DatabaseConnectionError(RuntimeError):
    """Raised when the configured NoSQL database is unavailable."""
    pass


def get_db(uri: str | None = None, db_name: str | None = None) -> Database:
    """Get or initialize the MongoDB database instance.
    
    Reuses the connection client across calls. If uri is not provided, reads MONGODB_URI
    or uses the durable queue URI and its default database.
    If no URI is set, initializes an in-memory NoSQL engine (mongomock) for local/test execution,
    guaranteeing zero repository-local JSON persistence.
    """
    global _CLIENT, _DB
    if _DB is not None:
        return _DB

    target_uri = uri or os.getenv("MONGODB_URI")
    target_db_name = db_name or os.getenv("MONGODB_DATABASE") or "kodeks"
    if not target_uri and (queue_uri := os.getenv("KODEKS_QUEUE_MONGODB_URI")):
        target_uri = queue_uri
        target_db_name = db_name

    if target_uri and not target_uri.startswith("mongomock://"):
        client = None
        try:
            client = pymongo.MongoClient(
                target_uri,
                serverSelectionTimeoutMS=int(os.getenv("MONGODB_TIMEOUT_MS", "5000")),
                connectTimeoutMS=int(os.getenv("MONGODB_TIMEOUT_MS", "5000")),
            )
            database = client[target_db_name] if target_db_name else client.get_default_database(default="kodeks")
            logger.info("Connecting to MongoDB (db: %s)", database.name)
            # Verify connectivity immediately
            client.admin.command("ping")
            _CLIENT = client
            _DB = database
        except Exception as exc:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            logger.error("Failed to connect to configured MongoDB database: %s", exc)
            raise DatabaseConnectionError(
                f"Configured MongoDB database is unreachable: {type(exc).__name__}"
            ) from exc
    else:
        # In-memory NoSQL engine for environments without active MongoDB daemon
        import mongomock
        logger.info("Initializing in-memory NoSQL database engine (db: %s)", target_db_name)
        client = mongomock.MongoClient()
        _CLIENT = client
        _DB = client[target_db_name]

    ensure_indexes(_DB)
    return _DB


def ensure_indexes(db: Database) -> None:
    """Create justified indexes for high-frequency SOT query patterns."""
    try:
        # Repositories collection
        db.repositories.create_index([("repository", pymongo.ASCENDING)], unique=True)

        # Symbols collection
        db.symbols.create_index([("repository", pymongo.ASCENDING), ("id", pymongo.ASCENDING)])
        db.symbols.create_index([("repository", 1), ("provenance.commit_sha", 1), ("aliases", 1)])
        db.symbols.create_index([("repository", pymongo.ASCENDING), ("file", pymongo.ASCENDING)])
        db.symbols.create_index([("repository", pymongo.ASCENDING), ("rel_file", pymongo.ASCENDING)])
        db.symbols.create_index([("repository", pymongo.ASCENDING), ("name", pymongo.ASCENDING)])

        # Dependency edges collection
        db.edges.create_index([("repository", pymongo.ASCENDING), ("to_symbol", pymongo.ASCENDING)])
        db.edges.create_index([("repository", pymongo.ASCENDING), ("commit_sha", pymongo.ASCENDING)])

        # Dependency regions collection
        db.regions.create_index([("repository", pymongo.ASCENDING), ("version_sha", pymongo.ASCENDING)])

        # Ready revisions and abandoned stages use separate predicates.
        db.sot_snapshots.create_index([("repository", 1), ("commit_sha", 1), ("state", 1), ("created_at", -1), ("_id", -1)])
        db.sot_snapshots.create_index([("repository", 1), ("state", 1), ("created_at", 1)])
        db.sot_symbols.create_index([("snapshot_id", 1), ("id", 1)], unique=True)
        db.sot_symbols.create_index([("snapshot_id", 1), ("aliases", 1)])
        db.sot_symbols.create_index([("snapshot_id", 1), ("rel_file", 1), ("id", 1)])
        db.sot_edges.create_index([("snapshot_id", 1), ("to_symbol", 1), ("from_symbol", 1), ("id", 1)])
        db.sot_edges.create_index([("snapshot_id", 1), ("from_symbol", 1), ("to_symbol", 1), ("id", 1)])
        db.sot_regions.create_index("snapshot_id")

        # Knowledge hypotheses collection
        db.hypotheses.create_index([("repository", pymongo.ASCENDING), ("provenance.verified", pymongo.ASCENDING)])
    except Exception as exc:
        logger.warning("Index creation warning: %s", exc)


def reset_db_client() -> None:
    """Reset and safely close cached client connection."""
    global _CLIENT, _DB
    if _CLIENT is not None:
        try:
            _CLIENT.close()
        except Exception:
            pass
    _CLIENT = None
    _DB = None


# Alias for explicit resource cleanup
close_db_client = reset_db_client

# Automatically close MongoClient upon interpreter termination to prevent ResourceWarning
atexit.register(reset_db_client)
