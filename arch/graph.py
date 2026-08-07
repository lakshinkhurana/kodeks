"""Generate a project-local Python function call graph with optional LLM docstrings."""
from __future__ import annotations
import argparse, ast, json, logging, os, time
from pathlib import Path
from typing import Any, Callable
import requests
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)
API_KEY, URL = os.getenv("AI_AGENT_KEY"), os.getenv("URL")
EXCLUDED = {".git", ".venv", "venv", "__pycache__", "node_modules"}

def _module(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts[-1:] == ["__init__"]: parts.pop()
    return ".".join(parts) or root.name

def get_python_files(root_dir: str | Path) -> list[str]:
    root = Path(root_dir)
    return sorted(str(p) for p in root.rglob("*.py") if not any(x in EXCLUDED for x in p.parts))

def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name): return node.id
    if isinstance(node, ast.Attribute):
        parent = _name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None

class _Collector(ast.NodeVisitor):
    def __init__(self, source: str, path: Path, root: Path):
        self.source, self.path, self.module = source, path, _module(path, root)
        self.functions: list[dict[str, Any]] = []
        self.imports: dict[str, str] = {}
        self.scope: list[str] = []
        self.current: dict[str, Any] | None = None
    def visit_Import(self, node):
        for alias in node.names: self.imports[alias.asname or alias.name.split(".")[0]] = alias.name
    def visit_ImportFrom(self, node):
        base = node.module or ""
        if node.level:
            parts, up = self.module.split(".")[:-1], max(node.level - 1, 0)
            base = ".".join(x for x in (*(parts[:-up] if up else parts), base) if x)
        for alias in node.names:
            if alias.name != "*": self.imports[alias.asname or alias.name] = ".".join(x for x in (base, alias.name) if x)
    def visit_ClassDef(self, node):
        self.scope.append(node.name); self.generic_visit(node); self.scope.pop()
    def visit_FunctionDef(self, node): self._function(node)
    def visit_AsyncFunctionDef(self, node): self._function(node)
    def _function(self, node):
        qualname = ".".join((*self.scope, node.name))
        func = {"id": f"{self.module}.{qualname}", "name": node.name, "qualname": qualname,
          "module": self.module, "file": str(self.path), "start_line": node.lineno,
          "end_line": node.end_lineno, "start_file": node.lineno, "docstring": ast.get_docstring(node, clean=True),
          "source": ast.get_source_segment(self.source, node) or "", "calls": [], "call_sites": [],
          "class_name": self.scope[-1] if self.scope else None, "imports": self.imports.copy()}
        old, self.current = self.current, func
        self.scope.append(node.name); self.generic_visit(node); self.scope.pop()
        self.current = old; self.functions.append(func)
    def visit_Call(self, node):
        if self.current is not None and (expression := _name(node.func)):
            self.current["calls"].append(expression)
            self.current["call_sites"].append({"expression": expression, "line": node.lineno, "column": node.col_offset})
        self.generic_visit(node)

def parse_file(filepath: str | Path, root_dir: str | Path | None = None) -> list[dict[str, Any]]:
    path = Path(filepath).resolve(); root = Path(root_dir).resolve() if root_dir else path.parent
    try:
        source = path.read_text(encoding="utf-8"); tree = ast.parse(source, filename=str(path), type_comments=True)
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        logger.warning("Skipping %s: %s", path, exc); return []
    collector = _Collector(source, path, root); collector.visit(tree); return collector.functions

def build_registry(functions: list[dict[str, Any]]) -> dict[str, Any]:
    by_name: dict[str, list[dict[str, Any]]] = {}
    for function in functions: by_name.setdefault(function["name"], []).append(function)
    return {"by_id": {x["id"]: x for x in functions}, "by_qualified": {f"{x['module']}.{x['qualname']}": x for x in functions}, "by_name": by_name}

def _resolve(caller: dict[str, Any], expression: str, registry: dict[str, Any]) -> dict[str, Any] | None:
    module, qualified, names, candidates = caller["module"], registry["by_qualified"], registry["by_name"], []
    if expression.startswith(("self.", "cls.")) and caller.get("class_name"):
        candidates.append(f"{module}.{caller['class_name']}.{expression.split('.', 1)[1]}")
    elif "." not in expression:
        if caller.get("class_name"): candidates.append(f"{module}.{caller['class_name']}.{expression}")
        candidates.append(f"{module}.{expression}")
        if len(names.get(expression, [])) == 1: return names[expression][0]
    else:
        first, rest = expression.split(".", 1)
        if imported := caller["imports"].get(first): candidates.append(f"{imported}.{rest}")
        candidates.append(f"{module}.{expression}")
    return next((qualified[x] for x in candidates if x in qualified), None)

def build_global_graph(functions: list[dict[str, Any]], registry: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    registry, edges, seen = registry or build_registry(functions), [], set()
    for caller in functions:
        for site in caller.get("call_sites", []):
            callee = _resolve(caller, site["expression"], registry)
            key = (caller["id"], callee["id"], site["line"]) if callee else None
            if key and key not in seen:
                seen.add(key); edges.append({"from": caller["id"], "from_file": caller["file"], "to": callee["id"], "to_file": callee["file"], "call": site["expression"], "line": site["line"]})
    return edges

def _json(text: str) -> dict[str, str]:
    text = text.strip()
    if text.startswith("```"): text = "\n".join(text.splitlines()[1:-1]).strip()
    value = json.loads(text)
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()): raise ValueError("Expected a string-to-string JSON object")
    return value

def generate_docstrings(functions: list[dict[str, Any]], *, post: Callable[..., requests.Response] = requests.post, sleep: Callable[[float], None] = time.sleep, max_attempts: int = 3) -> dict[str, str]:
    """Request id-keyed docstrings; retry HTTP 429 and 5xx responses."""
    if not functions or not URL or not API_KEY:
        if functions: logger.warning("LLM configuration missing; leaving docstrings empty")
        return {}
    items = [{"id": x["id"], "source": x["source"]} for x in functions]
    prompt = "Write one concise docstring for every function. Return ONLY JSON mapping each exact id to its docstring.\n\n" + json.dumps(items)
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    for attempt in range(max_attempts):
        try:
            response = post(f"{URL}?key={API_KEY}", headers={"Content-Type": "application/json"}, json=payload, timeout=30)
            if (response.status_code == 429 or response.status_code >= 500) and attempt + 1 < max_attempts:
                retry = response.headers.get("Retry-After", "")
                delay = float(retry) if retry.isdigit() else 2 ** attempt
                logger.warning("Docstring request returned %s; retrying in %ss", response.status_code, delay); sleep(delay); continue
            response.raise_for_status()
            text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
            valid = {x["id"] for x in functions}
            return {k: v.strip() for k, v in _json(text).items() if k in valid and v.strip()}
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            logger.warning("Docstring generation attempt %s/%s failed: %s", attempt + 1, max_attempts, exc)
            if attempt + 1 < max_attempts: sleep(2 ** attempt)
    return {}

def enrich_docstrings(functions: list[dict[str, Any]], batch_size: int = 20) -> None:
    missing = [x for x in functions if not x.get("docstring")]
    for start in range(0, len(missing), batch_size):
        batch, generated = missing[start:start + batch_size], generate_docstrings(missing[start:start + batch_size])
        for function in batch:
            if function["id"] in generated: function["docstring"] = generated[function["id"]]

def analyze_project(root_dir: str | Path, *, generate_missing_docstrings: bool = False) -> dict[str, Any]:
    root = Path(root_dir).resolve(); files = get_python_files(root)
    functions = [f for path in files for f in parse_file(path, root)]
    if generate_missing_docstrings: enrich_docstrings(functions)
    edges = build_global_graph(functions)
    for function in functions:
        for key in ("source", "call_sites", "imports"): function.pop(key, None)
    return {"root": str(root), "files_scanned": len(files), "functions": functions, "edges": edges}

def main() -> None:
    parser = argparse.ArgumentParser(description="Build a Python function call graph.")
    parser.add_argument("root", nargs="?", default="."); parser.add_argument("--output", default="function_graph.json")
    parser.add_argument("--generate-docstrings", action="store_true")
    args = parser.parse_args(); graph = analyze_project(args.root, generate_missing_docstrings=args.generate_docstrings)
    Path(args.output).write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(graph['functions'])} functions and {len(graph['edges'])} edges to {args.output}")
if __name__ == "__main__": main()