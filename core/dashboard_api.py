from datetime import timezone
from typing import Literal

import httpx
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict

from core.dashboard_auth import github_rate_limit, invalidate_session, require_same_origin, require_session
from core.dashboard_store import SEVERITIES, get_dashboard_db
from core.github_api import GITHUB_API_BASE, _headers

router = APIRouter(prefix="/api")
Status = Literal["open", "applied", "dismissed"]


class StatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status


def _pages(client, path, key):
    page = 1
    received = 0
    while True:
        response = client.get(path, params={"per_page": 100, "page": page})
        delay = github_rate_limit(response)
        if delay:
            raise HTTPException(429, "GitHub rate limit reached", headers={"Retry-After": str(delay)})
        response.raise_for_status()
        data = response.json()
        items = data[key]
        if not isinstance(items, list):
            raise ValueError("Invalid GitHub page")
        yield from items
        received += len(items)
        if not items or ("next" not in response.links and received >= data.get("total_count", 0)):
            return
        page += 1


def _installation_repos(client, installation_id):
    path = f"/user/installations/{installation_id}/repositories"
    try:
        return {int(repo["id"]): (repo["full_name"], installation_id)
                for repo in _pages(client, path, "repositories")}
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            # The installation disappeared during pagination. Discard even its earlier pages.
            return {}
        raise


def _installed_repos(request: Request, response: Response, session=Depends(require_session)):
    response.headers["Cache-Control"] = "private, no-store"
    repos = {}
    try:
        with httpx.Client(base_url=GITHUB_API_BASE, headers=_headers(session["access_token"]), timeout=10) as client:
            for install in _pages(client, "/user/installations", "installations"):
                if install.get("suspended_at"):
                    continue
                repos.update(_installation_repos(client, int(install["id"])))
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 401:
            invalidate_session(request)
            raise HTTPException(401, "Sign in again") from None
        if exc.response.status_code in (403, 404):
            raise HTTPException(403, "GitHub access unavailable") from None
        raise HTTPException(502, "GitHub unavailable") from None
    except (httpx.RequestError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(502, "GitHub unavailable") from None
    return repos


def accessible_repos(request: Request, response: Response, session=Depends(require_session)):
    installed = _installed_repos(request, response, session)
    return {key: name for key, (name, _) in installed.items()}


def require_repo(repos: dict[int, str], owner: str, name: str) -> int:
    full_name = f"{owner}/{name}".lower()
    for repo_id, value in repos.items():
        if value.lower() == full_name:
            return repo_id
    raise HTTPException(404, "Repository unavailable")


def _iso(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


@router.get("/session")
def current_session(response: Response, session=Depends(require_session)):
    response.headers["Cache-Control"] = "private, no-store"
    return {"login": session["login"]}


@router.get("/repos")
def repositories(repos=Depends(_installed_repos)):
    if not repos:
        return {"repos": []}
    db = get_dashboard_db()
    ids = {"$in": list(repos)}
    reviewed = {row["_id"]: _iso(row.get("last_review_at"))
                for row in db.repos.find({"_id": ids}, {"last_review_at": 1})}
    counts = db.suggestions.aggregate([
        {"$match": {"repo_id": ids, "status": "open"}},
        {"$group": {"_id": "$repo_id", "count": {"$sum": 1}}},
    ])
    opened = {row["_id"]: row["count"] for row in counts}
    result = [{"id": key, "full_name": name, "installation_id": installation_id,
               "open_count": opened.get(key, 0), "last_review_at": reviewed.get(key)}
              for key, (name, installation_id) in repos.items()]
    return {"repos": sorted(result, key=lambda row: row["full_name"].lower())}


def _boundary(item, operator):
    return {"$or": [
        {"created_at": {operator: item["created_at"]}},
        {"created_at": item["created_at"], "_id": {operator: item["_id"]}},
    ]}


def _suggestion_page(collection, query, fields, cursor, page, per_page):
    window = query.copy()
    reverse = False
    if cursor is not None:
        direction, _, key = cursor.partition(":")
        if direction not in ("next", "previous") or not ObjectId.is_valid(key):
            raise HTTPException(422, "Invalid suggestion cursor")
        # A status change can remove the anchor from the current filter.
        anchor = collection.find_one({"repo_id": query["repo_id"], "_id": ObjectId(key)}, {"created_at": 1})
        if not anchor:
            raise HTTPException(422, "Invalid suggestion cursor")
        reverse = direction == "previous"
        window.update(_boundary(anchor, "$gt" if reverse else "$lt"))
    order = 1 if reverse else -1
    rows = collection.find(window, {key: 1 for key in fields}).sort([("created_at", order), ("_id", order)])
    if cursor is None:
        rows = rows.skip((page - 1) * per_page)
    items = list(rows.limit(per_page + 1))
    more = len(items) > per_page
    if more:
        items.pop()
    opposite = False
    if items and (cursor is not None or page > 1):
        neighbor = _boundary(items[0], "$lt" if reverse else "$gt")
        opposite = collection.find_one({**query, **neighbor}, {"_id": 1}) is not None
    if reverse:
        items.reverse()
    has_previous, has_next = (more, opposite) if reverse else (opposite, more)
    previous_cursor = f"previous:{items[0]['_id']}" if has_previous else None
    next_cursor = f"next:{items[-1]['_id']}" if has_next else None
    return items, previous_cursor, next_cursor


@router.get("/repos/{owner}/{name}/suggestions")
def suggestions(owner: str, name: str, status: Status | None = None, severity: str | None = None,
                page: int = Query(1, ge=1, le=1_000_000), per_page: int = Query(30, ge=1, le=100),
                repos=Depends(accessible_repos), cursor: str | None = None):
    query = {"repo_id": require_repo(repos, owner, name)}
    if status:
        query["status"] = status
    if severity is not None:
        if severity not in SEVERITIES:
            raise HTTPException(422, "Invalid severity")
        query["severity"] = severity
    collection = get_dashboard_db().suggestions
    fields = ("pr_number", "file_path", "line_start", "line_end", "severity", "title",
              "explanation", "suggested_patch", "status", "created_at", "comment_url")
    items, previous_cursor, next_cursor = _suggestion_page(collection, query, fields, cursor, page, per_page)
    for item in items:
        item["id"] = str(item.pop("_id"))
        item["created_at"] = _iso(item["created_at"])
    return {"items": items, "page": page, "per_page": per_page, "total": collection.count_documents(query),
            "previous_cursor": previous_cursor, "next_cursor": next_cursor}


@router.patch("/suggestions/{suggestion_id}", dependencies=[Depends(require_session), Depends(require_same_origin)])
def update_status(suggestion_id: str, update: StatusUpdate, repos=Depends(accessible_repos)):
    if not ObjectId.is_valid(suggestion_id):
        raise HTTPException(404, "Suggestion unavailable")
    result = get_dashboard_db().suggestions.update_one(
        {"_id": ObjectId(suggestion_id), "repo_id": {"$in": list(repos)}},
        {"$set": {"status": update.status}},
    )
    if not result.matched_count:
        raise HTTPException(404, "Suggestion unavailable")
    return {"id": suggestion_id, "status": update.status}
