"""Generate a project-local Python function call graph with optional LLM docstrings."""
from __future__ import annotations
import argparse, ast, hashlib, json, logging, os, time
from pathlib import Path
from typing import Any, Callable

try:
    import httpx
except ImportError:
    class _HttpxStub:
        class HTTPError(Exception): pass
        @staticmethod
        def post(*args, **kwargs): pass
    httpx = _HttpxStub()

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    def load_dotenv(): pass

logger = logging.getLogger(__name__)
API_KEY, URL = os.getenv("AI_AGENT_KEY"), os.getenv("URL")
EXCLUDED = {".git", ".venv", "venv", "__pycache__", "node_modules", "dist", "build"}

def compute_ast_hash(node: ast.AST) -> str:
    """Compute deterministic SHA-256 hash of an AST node structure."""
    dumped = ast.dump(node, include_attributes=False)
    return hashlib.sha256(dumped.encode("utf-8")).hexdigest()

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

def _extract_params(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    params = []
    for arg in node.args.posonlyargs + node.args.args:
        annotation = ast.unparse(arg.annotation) if arg.annotation else None
        params.append(f"{arg.arg}: {annotation}" if annotation else arg.arg)
    if node.args.vararg:
        params.append(f"*{node.args.vararg.arg}")
    for arg in node.args.kwonlyargs:
        annotation = ast.unparse(arg.annotation) if arg.annotation else None
        params.append(f"{arg.arg}: {annotation}" if annotation else arg.arg)
    if node.args.kwarg:
        params.append(f"**{node.args.kwarg.arg}")
    return params

def _extract_return_type(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    if node.returns:
        try:
            return ast.unparse(node.returns)
        except Exception:
            return None
    return None

def _extract_decorators(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> list[str]:
    decorators = []
    for d in getattr(node, "decorator_list", []):
        try:
            decorators.append(ast.unparse(d))
        except Exception:
            name = _name(d)
            if name:
                decorators.append(name)
    return decorators

class _Collector(ast.NodeVisitor):
    def __init__(self, source: str, path: Path, root: Path):
        self.source, self.path, self.root = source, path, root
        self.module = _module(path, root)
        self.functions: list[dict[str, Any]] = []
        self.imports: dict[str, str] = {}
        self.scope: list[str] = []
        self.current: dict[str, Any] | None = None

    def visit_Import(self, node):
        for alias in node.names:
            self.imports[alias.asname or alias.name.split(".")[0]] = alias.name

    def visit_ImportFrom(self, node):
        base = node.module or ""
        if node.level:
            parts, up = self.module.split(".")[:-1], max(node.level - 1, 0)
            base = ".".join(x for x in (*(parts[:-up] if up else parts), base) if x)
        for alias in node.names:
            if alias.name != "*":
                self.imports[alias.asname or alias.name] = ".".join(x for x in (base, alias.name) if x)

    def visit_ClassDef(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node):
        self._function(node, is_async=False)

    def visit_AsyncFunctionDef(self, node):
        self._function(node, is_async=True)

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef, is_async: bool = False):
        qualname = ".".join((*self.scope, node.name))
        rel_file = str(self.path.relative_to(self.root)) if self.path.is_relative_to(self.root) else str(self.path)
        ast_hash = compute_ast_hash(node)
        params = _extract_params(node)
        return_type = _extract_return_type(node)
        decorators = _extract_decorators(node)

        func = {
            "id": f"{self.module}.{qualname}",
            "name": node.name,
            "qualname": qualname,
            "module": self.module,
            "file": str(self.path),
            "rel_file": rel_file,
            "start_line": node.lineno,
            "end_line": node.end_lineno or node.lineno,
            "start_file": node.lineno,
            "docstring": ast.get_docstring(node, clean=True),
            "source": ast.get_source_segment(self.source, node) or "",
            "ast_hash": ast_hash,
            "parameters": params,
            "return_type": return_type,
            "decorators": decorators,
            "is_async": is_async,
            "calls": [],
            "call_sites": [],
            "class_name": self.scope[-1] if self.scope else None,
            "imports": self.imports.copy(),
        }
        old, self.current = self.current, func
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()
        self.current = old
        self.functions.append(func)

    def visit_Call(self, node):
        if self.current is not None and (expression := _name(node.func)):
            self.current["calls"].append(expression)
            self.current["call_sites"].append({
                "expression": expression,
                "line": node.lineno,
                "column": node.col_offset
            })
        self.generic_visit(node)

def parse_file(filepath: str | Path, root_dir: str | Path | None = None) -> list[dict[str, Any]]:
    path = Path(filepath).resolve()
    root = Path(root_dir).resolve() if root_dir else path.parent
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path), type_comments=True)
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        logger.warning("Skipping %s: %s", path, exc)
        return []
    collector = _Collector(source, path, root)
    collector.visit(tree)
    return collector.functions

def build_registry(functions: list[dict[str, Any]]) -> dict[str, Any]:
    by_name: dict[str, list[dict[str, Any]]] = {}
    for function in functions:
        by_name.setdefault(function["name"], []).append(function)
    return {
        "by_id": {x["id"]: x for x in functions},
        "by_qualified": {f"{x['module']}.{x['qualname']}": x for x in functions},
        "by_name": by_name,
    }

def _resolve(caller: dict[str, Any], expression: str, registry: dict[str, Any]) -> dict[str, Any] | None:
    module, qualified, names, candidates = caller["module"], registry["by_qualified"], registry["by_name"], []
    if expression.startswith(("self.", "cls.")) and caller.get("class_name"):
        candidates.append(f"{module}.{caller['class_name']}.{expression.split('.', 1)[1]}")
    elif "." not in expression:
        if caller.get("class_name"):
            candidates.append(f"{module}.{caller['class_name']}.{expression}")
        candidates.append(f"{module}.{expression}")
        if len(names.get(expression, [])) == 1:
            return names[expression][0]
    else:
        first, rest = expression.split(".", 1)
        if imported := caller["imports"].get(first):
            candidates.append(f"{imported}.{rest}")
        candidates.append(f"{module}.{expression}")
    return next((qualified[x] for x in candidates if x in qualified), None)

def build_global_graph(functions: list[dict[str, Any]], registry: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    registry, edges, seen = registry or build_registry(functions), [], set()
    for caller in functions:
        for site in caller.get("call_sites", []):
            callee = _resolve(caller, site["expression"], registry)
            key = (caller["id"], callee["id"], site["line"]) if callee else None
            if key and key not in seen:
                seen.add(key)
                edges.append({
                    "from": caller["id"],
                    "from_file": caller["file"],
                    "to": callee["id"],
                    "to_file": callee["file"],
                    "call": site["expression"],
                    "line": site["line"]
                })
    return edges

def _json(text: str) -> dict[str, str]:
    text = text.strip()
    if text.startswith("```"):
        text = "\n".join(text.splitlines()[1:-1]).strip()
    value = json.loads(text)
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        raise ValueError("Expected a string-to-string JSON object")
    return value

def generate_docstrings(
    functions: list[dict[str, Any]],
    *,
    post: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_attempts: int = 3
) -> dict[str, str]:
    """Request id-keyed docstrings; retry HTTP 429 and 5xx responses."""
    post_fn = post or httpx.post
    if not functions or not URL or not API_KEY or not post_fn:
        if functions:
            logger.warning("LLM configuration missing; leaving docstrings empty")
        return {}
    items = [{"id": x["id"], "source": x["source"]} for x in functions]
    prompt = "Write one concise docstring for every function. Return ONLY JSON mapping each exact id to its docstring.\n\n" + json.dumps(items)
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    for attempt in range(max_attempts):
        try:
            response = post_fn(f"{URL}?key={API_KEY}", headers={"Content-Type": "application/json"}, json=payload, timeout=30)
            if (response.status_code == 429 or response.status_code >= 500) and attempt + 1 < max_attempts:
                retry = response.headers.get("Retry-After", "") if hasattr(response, "headers") else ""
                delay = float(retry) if str(retry).isdigit() else 2 ** attempt
                logger.warning("Docstring request returned %s; retrying in %ss", response.status_code, delay)
                sleep(delay)
                continue
            if hasattr(response, "raise_for_status"):
                response.raise_for_status()
            res_data = response.json()
            text = res_data["candidates"][0]["content"]["parts"][0]["text"]
            valid = {x["id"] for x in functions}
            return {k: v.strip() for k, v in _json(text).items() if k in valid and v.strip()}
        except Exception as exc:
            logger.warning("Docstring generation attempt %s/%s failed: %s", attempt + 1, max_attempts, exc)
            if attempt + 1 < max_attempts:
                sleep(2 ** attempt)
    return {}

def enrich_docstrings(functions: list[dict[str, Any]], batch_size: int = 20) -> None:
    missing = [x for x in functions if not x.get("docstring")]
    for start in range(0, len(missing), batch_size):
        batch = missing[start:start + batch_size]
        generated = generate_docstrings(batch)
        for function in batch:
            if function["id"] in generated:
                function["docstring"] = generated[function["id"]]

def analyze_project(root_dir: str | Path, *, generate_missing_docstrings: bool = False) -> dict[str, Any]:
    root = Path(root_dir).resolve()
    files = get_python_files(root)
    functions = [f for path in files for f in parse_file(path, root)]
    if generate_missing_docstrings:
        enrich_docstrings(functions)
    edges = build_global_graph(functions)
    for function in functions:
        for key in ("source", "call_sites", "imports"):
            function.pop(key, None)
    return {"root": str(root), "files_scanned": len(files), "functions": functions, "edges": edges}

def main() -> None:
    parser = argparse.ArgumentParser(description="Build a Python function call graph.")
    parser.add_argument("root", nargs="?", default=".")
    parser.add_argument("--output", default="function_graph.json")
    parser.add_argument("--generate-docstrings", action="store_true")
    args = parser.parse_args()
    graph = analyze_project(args.root, generate_missing_docstrings=args.generate_docstrings)
    Path(args.output).write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(graph['functions'])} functions and {len(graph['edges'])} edges to {args.output}")

if __name__ == "__main__":
    main()