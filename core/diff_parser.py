"""Validate model review locations against a unified diff."""

from collections import defaultdict
import re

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


def partition_review_comments(comments: list[dict[str, object]], diff: str, max_comments: int = 20) -> tuple[list[dict[str, object]], list[str]]:
    changed = changed_lines_by_file(diff)
    inline: list[dict[str, object]] = []
    general: list[str] = []
    for comment in comments:
        path, line, body = comment.get("file"), comment.get("line"), comment.get("comment")
        if not isinstance(body, str) or not body.strip():
            continue
        if isinstance(path, str) and isinstance(line, int) and line in changed.get(path, set()):
            if len(inline) < max_comments:
                inline.append({"path": path, "line": line, "side": "RIGHT", "body": body.strip()})
        else:
            loc = f" (`{path}:{line}`)" if path and line else f" (`{path}`)" if path else ""
            general.append(f"{body.strip()}{loc}")
    return inline, general


def validate_review_comments(comments: list[dict[str, object]], diff: str, max_comments: int = 20) -> list[dict[str, object]]:
    return partition_review_comments(comments, diff, max_comments)[0]