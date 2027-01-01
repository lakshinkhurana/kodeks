"""GitHub API client for pull-request review operations."""

import logging
from pathlib import PurePosixPath
import re
import time
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)
GITHUB_API_BASE = "https://api.github.com"


def _headers(token: str, accept: str = "application/vnd.github+json") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}


def is_transient_api_error(exc: httpx.HTTPError) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        limited = status == 403 and ("Retry-After" in exc.response.headers or exc.response.headers.get("X-RateLimit-Remaining") == "0")
        return limited or status == 429 or status >= 500
    return isinstance(exc, httpx.RequestError)


def get_pr_base_sha(token: str, owner: str, repo: str, pr_number: int, head_sha: str) -> str | None:
    base = get_pr_base(token, owner, repo, pr_number, head_sha)
    return base["sha"] if base else None


def get_pr_base(token: str, owner: str, repo: str, pr_number: int, head_sha: str) -> dict | None:
    pull = get_current_pr(token, owner, repo, pr_number, head_sha)
    return pull["base"] if pull else None


def get_current_pr(token: str, owner: str, repo: str, pr_number: int, head_sha: str) -> dict | None:
    response = httpx.get(f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}", headers=_headers(token), timeout=30)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Malformed GitHub PR response")
    state = data.get("state")
    head = data.get("head")
    if state not in ("open", "closed") or not isinstance(head, dict):
        raise ValueError("Malformed GitHub PR response")
    sha = head.get("sha")
    if not isinstance(sha, str) or not sha.strip():
        raise ValueError("GitHub PR response omitted the head commit")
    if state == "closed" or sha != head_sha:
        return None
    base_data = data.get("base")
    base = base_data.get("sha") if isinstance(base_data, dict) else None
    if not isinstance(base, str) or not base:
        raise ValueError("GitHub PR response omitted the base commit")
    return data


def is_current_branch_head(token: str, owner: str, repo: str, branch: str, sha: str) -> bool:
    try:
        response = httpx.get(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/branches/{quote(branch, safe='')}",
            headers=_headers(token), timeout=30,
        )
        response.raise_for_status()
        return (response.json().get("commit") or {}).get("sha") == sha
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        logger.warning("Unable to verify branch head for %s/%s", owner, repo)
        return False


MAX_DIFF_BYTES = 10 * 1024 * 1024


class DiffLimitExceeded(Exception):
    """The pull request diff exceeded the download budget."""


def fetch_pr_diff(token: str, owner: str, repo: str, pr_number: int) -> str | None:
    try:
        with httpx.stream("GET", f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}",
                          headers={**_headers(token, "application/vnd.github.diff"), "Accept-Encoding": "identity"}, timeout=30) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                logger.warning("Unexpected content encoding for %s/%s PR #%s diff", owner, repo, pr_number)
                return None
            content = bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                if len(content) + len(chunk) > MAX_DIFF_BYTES or response.num_bytes_downloaded > MAX_DIFF_BYTES:
                    raise DiffLimitExceeded("Pull request diff exceeds download limit")
                content.extend(chunk)
            return content.decode(response.encoding or "utf-8", errors="replace")
    except httpx.HTTPError as exc:
        if is_transient_api_error(exc):
            raise
        logger.warning("Unable to fetch %s/%s PR #%s diff", owner, repo, pr_number)
        return None


_MAX_SOURCE_FILE_BYTES = 96 * 1024
_MAX_SOURCE_FILES = 8
_SOURCE_DEADLINE_SECONDS = 6
_BASE_EXCERPT_DEADLINE_SECONDS = 3.0


def fetch_base_sources(token, owner, repo, base_sha, paths, *, max_files=2, deadline_seconds=_BASE_EXCERPT_DEADLINE_SECONDS):
    """Fetch a bounded set of unchanged base-commit Python files under an independent deadline."""
    if (not token or not isinstance(base_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", base_sha)
            or max_files <= 0 or deadline_seconds <= 0):
        return {}
    targets = [
        path for path in dict.fromkeys(paths)
        if isinstance(path, str) and path.endswith(".py") and _safe_path(path)
    ][:max_files]
    if not targets:
        return {}
    deadline = time.monotonic() + deadline_seconds
    sources = {}
    with httpx.Client(follow_redirects=False) as client:
        for path in targets:
            if time.monotonic() >= deadline:
                break
            try:
                sources[path] = _read_python(client, token, owner, repo, path, base_sha, deadline)
            except (httpx.HTTPError, UnicodeError, ValueError):
                continue
    return sources


def fetch_review_sources(token, owner, repo, base_sha, head_sha, diff):
    """Read only changed Python files at immutable commits within one time budget."""
    from core.diff_parser import changed_files_for_context

    if not all(isinstance(sha,str) and re.fullmatch(r"[0-9a-fA-F]{40}",sha) for sha in (base_sha,head_sha)):
        return {}
    files=[]
    for section in re.split(r"(?=^diff --git )",diff,flags=re.MULTILINE):
        names=changed_files_for_context(section)
        if not names:
            continue
        first,last=names[0],names[-1]
        header=section.split("\n@@ ",1)[0]
        if re.search(r"(?:\s|^)(?:120000|160000)(?:\s|$)",header):
            continue
        before=None if "--- /dev/null" in header.splitlines() else first
        after=None if "+++ /dev/null" in header.splitlines() else last
        if any(path and not _safe_path(path) for path in (before,after)):
            continue
        if any(path and path.endswith(".py") for path in (before,after)):
            files.append((before,after,section))
    deadline=time.monotonic()+_SOURCE_DEADLINE_SECONDS
    sources={}
    with httpx.Client(follow_redirects=False) as client:
        for before,after,section in files[:_MAX_SOURCE_FILES]:
            if time.monotonic()>=deadline:
                break
            try:
                old=_read_python(client,token,owner,repo,before,base_sha,deadline) if before else None
                new=_read_python(client,token,owner,repo,after,head_sha,deadline) if after else None
            except (httpx.HTTPError,UnicodeError,ValueError):
                # A missing/oversized member is not evidence of a source addition or deletion.
                continue
            if not _matches_diff(old or "",new or "",section):
                continue
            if before and before.endswith(".py"):
                sources[before]=(old,new if before==after else None)
            if after and after!=before and after.endswith(".py"):
                sources[after]=(None,new)
    return sources


def _safe_path(path):
    parsed=PurePosixPath(path)
    return (not parsed.is_absolute() and "\\" not in path
            and all(part not in {"",".",".."} for part in path.split("/")))


def _matches_diff(old,new,section):
    """Require the immutable sources to match the GitHub patch, including outside its hunks."""
    before=old.splitlines()
    rebuilt=[]
    offset=0
    lines=iter(section.splitlines())
    for line in lines:
        hunk=re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@",line)
        if not hunk:
            continue
        removed,added=int(hunk[2] or 1),int(hunk[4] or 1)
        start=int(hunk[1])-(1 if removed else 0)
        if not offset<=start<=len(before):
            return False
        rebuilt.extend(before[offset:start])
        offset=start
        if len(rebuilt)!=int(hunk[3])-(1 if added else 0):
            return False
        while removed or added:
            item=next(lines,"")
            if item.startswith("\\ No newline"):
                continue
            if not item or item[0] not in " +-":
                return False
            if item[0] in " -":
                if removed<=0 or offset>=len(before) or before[offset]!=item[1:]:
                    return False
                removed-=1
                offset+=1
            if item[0] in " +":
                if added<=0:
                    return False
                added-=1
                rebuilt.append(item[1:])
    rebuilt.extend(before[offset:])
    return rebuilt==new.splitlines()


def _read_python(client,token,owner,repo,path,sha,deadline):
    remaining=deadline-time.monotonic()
    if remaining<=0:
        raise ValueError("Source time budget exhausted")
    endpoint=f"{GITHUB_API_BASE}/repos/{quote(owner,safe='')}/{quote(repo,safe='')}/contents/{quote(path,safe='/')}"
    headers={**_headers(token,"application/vnd.github.raw+json"),"Accept-Encoding":"identity"}
    with client.stream("GET",endpoint,headers=headers,params={"ref":sha},timeout=min(remaining,2.0)) as response:
        response.raise_for_status()
        if response.headers.get("content-encoding","identity").lower()!="identity":
            raise ValueError("Unexpected source encoding")
        result=bytearray()
        for chunk in response.iter_bytes(chunk_size=16384):
            if time.monotonic()>deadline or len(result)+len(chunk)>_MAX_SOURCE_FILE_BYTES:
                raise ValueError("Source read budget exhausted")
            result.extend(chunk)
    return result.decode("utf-8")


def get_default_branch(token,owner,repo):
    try:
        response=httpx.get(
            f"{GITHUB_API_BASE}/repos/{quote(owner,safe='')}/{quote(repo,safe='')}",
            headers=_headers(token),timeout=5.0,
        )
        response.raise_for_status()
        branch=response.json().get("default_branch")
        return branch if isinstance(branch,str) and branch else None
    except (httpx.HTTPError,ValueError,AttributeError):
        return None


def create_pr_review(
    token: str,
    owner: str,
    repo: str,
    pr_number: int,
    head_sha: str,
    comments: list[dict[str, object]],
    body: str = "Kodeks automated review",
    event: str = "COMMENT",
    *,
    retry_transient: bool = False,
) -> dict | None:
    if not comments and not body:
        return None
    try:
        payload: dict[str, object] = {"commit_id": head_sha, "body": body, "event": event}
        if comments:
            payload["comments"] = comments
        response = httpx.post(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            headers=_headers(token),
            json=payload,
            timeout=30,
        )
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        if retry_transient and is_transient_api_error(exc):
            raise
        logger.warning("Unable to publish %s/%s PR #%s review: %s", owner, repo, pr_number, exc)
        return None


def find_review(token: str, owner: str, repo: str, pr_number: int, head_sha: str, marker: str) -> str | None:
    review = find_review_details(token, owner, repo, pr_number, head_sha, marker, completed_only=True)
    return review["html_url"] if review else None


def find_review_details(
    token: str, owner: str, repo: str, pr_number: int, head_sha: str, marker: str, *, completed_only: bool = False,
) -> dict | None:
    url = f"{GITHUB_API_BASE}/repos/{owner}/{repo}/pulls/{pr_number}/reviews"
    for page in range(1, 11):
        response = httpx.get(url, params={"per_page": 100, "page": page}, headers=_headers(token), timeout=30)
        response.raise_for_status()
        reviews = response.json()
        if not isinstance(reviews, list):
            raise ValueError("Invalid GitHub review list")
        for review in reviews:
            body = review.get("body") or ""
            if completed_only and (
                not body.startswith("### Kodeks Automated Review\n\n")
                or body.startswith("### Kodeks Automated Review\n\nWe are currently experiencing heavy traffic")
            ):
                continue
            if (review.get("commit_id") == head_sha and (review.get("user") or {}).get("type") == "Bot"
                    and marker in body and review.get("html_url")):
                return review
        if "next" not in response.links:
            return None
    raise ValueError("GitHub review list exceeds reconciliation budget")


def post_pr_comment(
    token: str,
    owner: str,
    repo: str,
    pr_number: int,
    body: str,
) -> dict | None:
    """Post an issue comment directly to the PR discussion."""
    if not body:
        return None
    try:
        response = httpx.post(
            f"{GITHUB_API_BASE}/repos/{owner}/{repo}/issues/{pr_number}/comments",
            headers=_headers(token),
            json={"body": body},
            timeout=30,
        )
        if hasattr(response, "raise_for_status"):
            response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        logger.warning("Unable to post comment on %s/%s PR #%s: %s", owner, repo, pr_number, exc)
        return None
