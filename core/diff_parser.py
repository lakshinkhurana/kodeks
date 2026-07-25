"""Utilities for validating review locations against unified pull-request diffs."""

from collections import defaultdict
import re


_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def changed_lines_by_file(diff: str) -> dict[str, set[int]]:
    """Return added line numbers keyed by repository-relative path."""
    changed_lines: dict[str, set[int]] = defaultdict(set)
    current_path: str | None = None
    new_line: int | None = None

    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:]
            current_path = path[2:] if path.startswith("b/") else None
            new_line = None
            continue

        hunk_match = _HUNK_HEADER.match(line)
        if hunk_match:
            new_line = int(hunk_match.group(1))
            continue

        if current_path is None or new_line is None:
            continue
        if line.startswith("+"):
            changed_lines[current_path].add(new_line)
            new_line += 1
        elif line.startswith("-"):
            continue
        elif line.startswith(" "):
            new_line += 1

    return dict(changed_lines)


def validate_review_comments(
    comments: list[dict[str, object]], diff: str, max_comments: int = 20
) -> list[dict[str, object]]:
    """Keep only LLM comments that point to newly added PR lines."""
    changed_lines = changed_lines_by_file(diff)
    valid_comments: list[dict[str, object]] = []

    for comment in comments:
        path = comment.get("file")
        line = comment.get("line")
        body = comment.get("comment")
        if not isinstance(path, str) or not isinstance(line, int) or not isinstance(body, str):
            continue
        if not body.strip() or line not in changed_lines.get(path, set()):
            continue
        valid_comments.append(
            {"path": path, "line": line, "side": "RIGHT", "body": body.strip()}
        )
        if len(valid_comments) >= max_comments:
            break

    return valid_comments