"""Validate model review locations against a unified diff."""

from collections import defaultdict
import re
import shlex

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def changed_lines_by_file(diff: str) -> dict[str, set[int]]:
    result: dict[str, set[int]] = defaultdict(set)
    path: str | None = None
    new_line: int | None = None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            candidate = line[4:]
            path = candidate[2:] if candidate.startswith("b/") else None
            new_line = None
        elif match := _HUNK.match(line):
            new_line = int(match.group(1))
        elif path is not None and new_line is not None:
            if line.startswith("+"):
                result[path].add(new_line)
                new_line += 1
            elif line.startswith(" "):
                new_line += 1
    return dict(result)


def changed_files_for_context(diff: str) -> list[str]:
    """Collect both sides of changed files, including deletions and renames."""
    paths: dict[str, None] = {}
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            try:
                parts = shlex.split(line[11:])
            except ValueError:
                continue
            if len(parts) == 2:
                for path, prefix in zip(parts, ("a/", "b/")):
                    if path.startswith(prefix):
                        paths[path[2:]] = None
        elif line.startswith("@@ "):
            in_hunk = True
        elif not in_hunk and line.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            paths[line.split(" ", 2)[2]] = None
        elif not in_hunk and line.startswith(("--- ", "+++ ")):
            path = line[4:].split("\t", 1)[0]
            if path.startswith(("a/", "b/")):
                paths[path[2:]] = None
    return list(paths)


def partition_review_comments(comments: list[dict[str, object]], diff: str, max_comments: int = 20,
                              *, published=None) -> tuple[list[dict[str, object]], list[str]]:
    changed = changed_lines_by_file(diff)
    inline: list[dict[str, object]] = []
    general: list[str] = []
    for comment in comments:
        path, line, body = comment.get("file"), comment.get("line"), comment.get("comment")
        if not isinstance(body, str) or not body.strip():
            continue
        is_inline = isinstance(path, str) and isinstance(line, int) and line in changed.get(path, set())
        if is_inline:
            if len(inline) >= max_comments:
                continue
            inline.append({"path": path, "line": line, "side": "RIGHT", "body": body.strip()})
        else:
            loc = f" (`{path}:{line}`)" if path and line else f" (`{path}`)" if path else ""
            general.append(f"{body.strip()}{loc}")
        if published is not None:
            published.append((comment, is_inline))
    return inline, general


def validate_review_comments(comments: list[dict[str, object]], diff: str, max_comments: int = 20) -> list[dict[str, object]]:
    return partition_review_comments(comments, diff, max_comments)[0]
