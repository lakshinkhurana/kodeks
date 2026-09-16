"""One-time migration script: transfers persistent repository SOT JSON data to NoSQL collections."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from arch.sot.db import get_db

logger = logging.getLogger(__name__)


def migrate_file(file_path: Path, db: Any) -> dict[str, Any]:
    """Migrate a single sot.json file into NoSQL collections."""
    if not file_path.exists():
        return {"file": str(file_path), "status": "skipped_not_found"}

    raw = json.loads(file_path.read_text(encoding="utf-8"))
    repo = raw.get("repository")
    commit_sha = raw.get("commit_sha", "HEAD")

    if not repo:
        return {"file": str(file_path), "status": "error_no_repository"}

    # 1. Repository metadata
    db.repositories.replace_one(
        {"_id": repo},
        {
            "_id": repo,
            "repository": repo,
            "commit_sha": commit_sha,
        },
        upsert=True,
    )

    # 2. Symbols
    symbols_data = raw.get("symbols", {})
    symbols_count = 0
    for sym_id, sym in symbols_data.items():
        doc_id = f"{repo}:{sym_id}"
        sym_doc = {**sym, "_id": doc_id, "id": sym_id, "repository": repo}
        db.symbols.replace_one({"_id": doc_id}, sym_doc, upsert=True)
        symbols_count += 1

    # 3. Edges
    edges_data = raw.get("edges", [])
    edges_count = 0
    for edge in edges_data:
        edge_id = edge.get("id") or f"{edge.get('from_symbol')}->{edge.get('to_symbol')}"
        doc_id = f"{repo}:{edge_id}"
        edge_doc = {**edge, "_id": doc_id, "id": edge_id, "repository": repo}
        db.edges.replace_one({"_id": doc_id}, edge_doc, upsert=True)
        edges_count += 1

    # 4. Regions
    regions_data = raw.get("regions", {})
    regions_count = 0
    for reg_id, reg in regions_data.items():
        doc_id = f"{repo}:{reg_id}"
        reg_doc = {**reg, "_id": doc_id, "id": reg_id, "repository": repo}
        db.regions.replace_one({"_id": doc_id}, reg_doc, upsert=True)
        regions_count += 1

    # 5. Hypotheses
    hypotheses_data = raw.get("hypotheses", {})
    hypotheses_count = 0
    for hyp_id, hyp in hypotheses_data.items():
        doc_id = f"{repo}:{hyp_id}"
        hyp_doc = {**hyp, "_id": doc_id, "id": hyp_id, "repository": repo}
        db.hypotheses.replace_one({"_id": doc_id}, hyp_doc, upsert=True)
        hypotheses_count += 1

    return {
        "repository": repo,
        "commit_sha": commit_sha,
        "symbols": symbols_count,
        "edges": edges_count,
        "regions": regions_count,
        "hypotheses": hypotheses_count,
        "status": "migrated",
    }


def migrate_all_repositories(base_dir: str | Path = "data/repos", db: Any = None) -> list[dict[str, Any]]:
    """Scan base_dir for all repository sot.json files and migrate into database."""
    target_db = db if db is not None else get_db()
    results = []
    base_path = Path(base_dir)

    if not base_path.exists():
        return results

    for json_file in base_path.glob("*/sot.json"):
        res = migrate_file(json_file, target_db)
        results.append(res)
        logger.info("Migrated %s: %s", json_file, res)

    return results


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    db = get_db()
    res = migrate_all_repositories(db=db)
    print("Migration results:", json.dumps(res, indent=2))
