import re
from pathlib import PurePosixPath, PureWindowsPath

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from arch.sot.db import get_db
from core.dashboard_api import accessible_repos, require_repo
from core.dashboard_auth import github_rate_limit, invalidate_session, require_session
from core.github_api import GITHUB_API_BASE, _headers

router = APIRouter(prefix="/api")
MAX_NODES = 1500
MAX_EDGES = 6000


def _verified_commit(request, token, repository, sha):
    if not re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", sha):
        return False
    try:
        response = httpx.get(f"{GITHUB_API_BASE}/repos/{repository}/commits/{sha}",
                             headers=_headers(token), timeout=10)
        if response.status_code == 401:
            invalidate_session(request)
            raise HTTPException(401, "Sign in again")
        delay = github_rate_limit(response)
        if delay:
            raise HTTPException(429, "GitHub rate limit reached", headers={"Retry-After": str(delay)})
        if response.status_code in (403, 404, 409, 422):
            return False
        response.raise_for_status()
        return response.json().get("sha") == sha
    except (httpx.HTTPError, ValueError, AttributeError):
        raise HTTPException(502, "GitHub unavailable") from None


def _relative_file(value):
    if not value or PureWindowsPath(value).anchor:
        return ""
    path = PurePosixPath(value.replace("\\", "/"))
    return "" if ".." in path.parts else str(path)


def _snapshot(db, repository, sha):
    query = {"repository": repository, "provenance.commit_sha": sha}
    fields = {"id": 1, "name": 1, "qualname": 1, "rel_file": 1, "start_line": 1, "_id": 0}
    symbols = db.symbols.find(query, fields).sort("id", 1).limit(MAX_NODES + 1)
    nodes = [{"id": s["id"], "name": s["name"], "qualname": s["qualname"],
              "file": _relative_file(s.get("rel_file")), "line": s["start_line"]} for s in symbols]
    truncated = len(nodes) > MAX_NODES
    nodes = nodes[:MAX_NODES]
    ids = [node["id"] for node in nodes]
    records = db.edges.aggregate([
        {"$match": {"repository": repository, "commit_sha": sha,
                    "from_symbol": {"$in": ids}, "to_symbol": {"$in": ids}}},
        {"$group": {"_id": {"source": "$from_symbol", "target": "$to_symbol"}, "count": {"$sum": 1}}},
        {"$sort": {"_id.source": 1, "_id.target": 1}},
        {"$limit": MAX_EDGES + 1},
    ])
    edges = [{**record["_id"], "count": record["count"]} for record in records]
    return {"commit_sha": sha, "nodes": nodes, "edges": edges[:MAX_EDGES],
            "truncated": truncated or len(edges) > MAX_EDGES}


@router.get("/repos/{owner}/{name}/graph")
def graph(owner: str, name: str, request: Request, repos=Depends(accessible_repos), session=Depends(require_session)):
    repo_id = require_repo(repos, owner, name)
    repository = repos[repo_id]
    db = get_db()
    empty = {"commit_sha": None, "nodes": [], "edges": [], "truncated": False}
    marker = db.repositories.find_one({"_id": repository})
    if not marker or not marker.get("commit_sha"):
        return empty
    sha = marker["commit_sha"]
    if marker.get("repo_id") is None:
        if not _verified_commit(request, session["access_token"], repository, sha):
            return empty
    elif marker["repo_id"] != repo_id:
        return empty

    result = _snapshot(db, repository, sha)
    # replace_snapshot removes the marker before replacing symbols and edges.
    if db.repositories.find_one({"_id": repository}) != marker:
        raise HTTPException(503, "Repository index is updating", headers={"Retry-After": "5"})
    return result
