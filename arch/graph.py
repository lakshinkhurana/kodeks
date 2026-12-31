"""Generate a project-local Python function call graph with optional LLM docstrings."""
from __future__ import annotations
import argparse, ast, hashlib, io, json, logging, os, posixpath, time
from dataclasses import dataclass
from importlib.util import resolve_name
from pathlib import Path
from typing import Any, Callable

import httpx
from dotenv import load_dotenv

load_dotenv()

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
    return ".".join(parts) or "__init__"

def _has_symlink_component(path: Path, base: Path) -> bool:
    cur = base
    for part in path.relative_to(base).parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def get_python_files(root_dir: str | Path) -> list[str]:
    root = Path(root_dir)
    root_resolved = root.resolve()
    files: list[str] = []
    for p in root.rglob("*.py"):
        if p.is_symlink():
            continue
        try:
            rel_parts = p.relative_to(root).parts
        except ValueError:
            continue
        if any(x in EXCLUDED for x in rel_parts):
            continue
        if _has_symlink_component(p, root) or not p.is_file():
            continue
        try:
            resolved = p.resolve()
        except (OSError, RuntimeError):
            continue
        if not resolved.is_relative_to(root_resolved):
            continue
        files.append(str(p))
    return sorted(files)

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

@dataclass(frozen=True)
class _Binding:
    target: str
    kind: str = "name"


def _import_bindings(node, package):
    if isinstance(node, ast.Import):
        return {alias.asname or alias.name.split(".")[0]:
                _Binding(alias.name if alias.asname else alias.name.split(".")[0])
                for alias in node.names}
    module = node.module or ""
    if node.level:
        if not package:
            return {}
        try:
            module = resolve_name("." * node.level + module, package)
        except ImportError:
            return {}
    return {alias.asname or alias.name: _Binding(".".join(filter(None, (module,alias.name))))
            for alias in node.names if alias.name != "*"}


class _Locals(ast.NodeVisitor):
    def __init__(self):
        self.names = set()
        self.external = set()

    def visit_Name(self, node):
        if isinstance(node.ctx,(ast.Store,ast.Del)):
            self.names.add(node.id)

    def visit_Import(self, node):
        self.names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)

    visit_ImportFrom = visit_Import

    def visit_FunctionDef(self, node):
        self.names.add(node.name)

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def visit_Global(self, node):
        self.external.update(node.names)

    visit_Nonlocal = visit_Global

    def visit_Lambda(self, node):
        pass

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_Lambda

    def visit_ExceptHandler(self, node):
        if node.name:
            self.names.add(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self,node):
        if node.name:
            self.names.add(node.name)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self,node):
        if node.rest:
            self.names.add(node.rest)
        self.generic_visit(node)


class _ReadNames(_Locals):
    def visit_Name(self,node):
        if isinstance(node.ctx,ast.Load):
            self.names.add(node.id)


def _read_names(node):
    names = _ReadNames()
    names.visit(node)
    return sorted(names.names)


def _outer_reads(node: ast.AST) -> set[str]:
    reads: set[str] = set()

    def visit(cur: ast.AST, shadowed: frozenset[str]) -> None:
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(cur, ast.Lambda):
            visit(cur.body, shadowed | {a.arg for a in _arguments(cur)})
            return
        if isinstance(cur, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            bound = shadowed
            for gen in cur.generators:
                visit(gen.iter, bound)
                targets = {
                    t.id for t in ast.walk(gen.target)
                    if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store)
                }
                bound = bound | targets
                for cond in gen.ifs:
                    visit(cond, bound)
            if isinstance(cur, ast.DictComp):
                visit(cur.key, bound)
                visit(cur.value, bound)
            else:
                visit(cur.elt, bound)
            return
        if isinstance(cur, ast.Name) and isinstance(cur.ctx, ast.Load):
            if cur.id not in shadowed:
                reads.add(cur.id)
            return
        for child in ast.iter_child_nodes(cur):
            visit(child, shadowed)

    visit(node, frozenset())
    return reads


def _target_names(target: ast.AST) -> set[str]:
    names: set[str] = set()
    stack = [target]
    while stack:
        cur = stack.pop()
        if isinstance(cur, ast.Name):
            names.add(cur.id)
        elif isinstance(cur, ast.Starred):
            stack.append(cur.value)
        elif isinstance(cur, (ast.Tuple, ast.List)):
            stack.extend(cur.elts)
        elif isinstance(cur, (ast.Subscript, ast.Attribute)):
            root = cur.value
            while isinstance(root, (ast.Subscript, ast.Attribute)):
                root = root.value
            if isinstance(root, ast.Name):
                names.add(root.id)
    return names


class _ResultUses(_Locals):
    def __init__(self, params=()):
        super().__init__()
        self.params = frozenset(params)
        self.writes = {}
        self.reads = {}
        self.returned = set()
        self.assignments = {}
        self.return_sites = []
        self.returns = []
        self.direct_copies = {}
        self.deps = {}

    def visit_Name(self,node):
        if isinstance(node.ctx,(ast.Store,ast.Del)):
            self.writes[node.id] = self.writes.get(node.id,0)+1

    def visit_Import(self, node):
        for alias in node.names:
            bound = alias.asname or alias.name.split(".")[0]
            if bound and bound != "*":
                self.writes[bound] = self.writes.get(bound, 0) + 1

    visit_ImportFrom = visit_Import

    def visit_FunctionDef(self, node):
        self.writes[node.name] = self.writes.get(node.name, 0) + 1

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def visit_ExceptHandler(self, node):
        if node.name:
            self.writes[node.name] = self.writes.get(node.name, 0) + 1
        self.generic_visit(node)

    def visit_MatchAs(self, node):
        if node.name:
            self.writes[node.name] = self.writes.get(node.name, 0) + 1
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node):
        if node.rest:
            self.writes[node.rest] = self.writes.get(node.rest, 0) + 1
        self.generic_visit(node)

    def visit_Subscript(self,node):
        if (isinstance(node.ctx,ast.Load) and isinstance(node.value,ast.Name)
                and isinstance(node.slice,ast.Constant) and isinstance(node.slice.value,str)):
            self.reads.setdefault(node.value.id,[]).append((node.lineno,node.slice.value))
        self.generic_visit(node)

    def _record_assignment(self,targets,value,line,col):
        if value is not None:
            reads = _read_names(value)
            outer_reads = _outer_reads(value)
            for target in targets:
                for name in _target_names(target):
                    self.deps.setdefault(name, set()).update(outer_reads)
                if isinstance(target,ast.Name):
                    self.assignments[target.id] = (line,reads)
                    if isinstance(value, ast.Name):
                        self.direct_copies[target.id] = ((line, col), value.id)

    def visit_Assign(self,node):
        self._record_assignment(node.targets,node.value,node.lineno,node.col_offset)
        self.generic_visit(node)

    def visit_AnnAssign(self,node):
        self._record_assignment([node.target],node.value,node.lineno,node.col_offset)
        self.generic_visit(node)

    def visit_NamedExpr(self, node):
        self.deps.setdefault(node.target.id, set()).update(_outer_reads(node.value))
        self.generic_visit(node)

    def visit_AugAssign(self, node):
        reads = _outer_reads(node.value)
        for name in _target_names(node.target):
            self.deps.setdefault(name, set()).update(reads)
        self.generic_visit(node)

    def visit_For(self, node):
        iter_reads = _outer_reads(node.iter)
        for name in _target_names(node.target):
            self.deps.setdefault(name, set()).update(iter_reads)
        self.generic_visit(node)

    visit_AsyncFor = visit_For

    def visit_With(self, node):
        for item in node.items:
            if item.optional_vars is not None:
                ctx_reads = _outer_reads(item.context_expr)
                for name in _target_names(item.optional_vars):
                    self.deps.setdefault(name, set()).update(ctx_reads)
        self.generic_visit(node)

    visit_AsyncWith = visit_With

    def visit_Match(self, node):
        subj_reads = _outer_reads(node.subject)
        for case in node.cases:
            for pat in ast.walk(case.pattern):
                if isinstance(pat, (ast.MatchAs, ast.MatchStar)) and pat.name:
                    self.deps.setdefault(pat.name, set()).update(subj_reads)
                elif isinstance(pat, ast.MatchMapping) and pat.rest:
                    self.deps.setdefault(pat.rest, set()).update(subj_reads)
        self.generic_visit(node)

    def visit_Return(self,node):
        self.returns.append(((node.lineno, node.col_offset), node, _outer_reads(node.value) if node.value else set()))
        if node.value:
            self.return_sites.extend((name,node.lineno,0) for name in _read_names(node.value))
            self.visit(node.value)

    def trace_returns(self):
        todo, seen = list(reversed(self.return_sites)), set()
        while todo and len(seen)<128:
            name,line,depth = todo.pop()
            if (name,line) in seen or self.writes.get(name)!=1 or depth>8:
                continue
            seen.add((name,line))
            assigned,reads = self.assignments.get(name,(line,[]))
            if assigned>=line:
                continue
            self.returned.add(name)
            todo.extend((dependency,assigned,depth+1) for dependency in reversed(reads))

    def is_forwarded(self, assign_stmt, roots):
        root_pos = (assign_stmt.lineno, assign_stmt.col_offset)
        chain = {
            name: root_pos
            for name in roots
            if self.writes.get(name) == 1 and name not in self.params and name not in self.external
        }
        if not chain:
            return False
        changed = True
        while changed:
            changed = False
            for dst, (dst_pos, src) in self.direct_copies.items():
                if (
                    dst not in chain
                    and src in chain
                    and dst_pos > chain[src]
                    and self.writes.get(dst) == 1
                    and dst not in self.params
                    and dst not in self.external
                ):
                    chain[dst] = dst_pos
                    changed = True

        derived: set[str] = set()
        changed = True
        while changed:
            changed = False
            tracked = set(chain) | derived
            for name, read_set in self.deps.items():
                if name not in chain and name not in derived and read_set.intersection(tracked):
                    derived.add(name)
                    changed = True

        tracked = set(chain) | derived
        direct_hit = False
        for ret_pos, ret_node, ret_reads in self.returns:
            if ret_node.value is None or not ret_reads.intersection(tracked):
                continue
            if (
                isinstance(ret_node.value, ast.Name)
                and ret_node.value.id in chain
                and ret_pos > chain[ret_node.value.id]
            ):
                direct_hit = True
            else:
                return False
        return direct_hit


def _lookup(node, bindings, attributes):
    if isinstance(node, ast.Name):
        return bindings.get(node.id)
    if isinstance(node,ast.Attribute):
        expression = _name(node)
        if expression in bindings:
            return bindings[expression]
    if isinstance(node, ast.Attribute) and (owner := _lookup(node.value,bindings,attributes)):
        if owner.kind == "instance":
            return attributes.get(owner.target,{}).get(node.attr)
        if owner.kind == "name":
            return _Binding(f"{owner.target}.{node.attr}")
    return None


def _annotation(node, bindings, attributes):
    if isinstance(node,ast.Constant) and isinstance(node.value,str):
        try:
            node = ast.parse(node.value,mode="eval").body
        except SyntaxError:
            return None
    if isinstance(node,ast.Subscript):
        alias = _lookup(node.value,bindings,attributes)
        qualified = alias.target if alias else _name(node.value) or ""
        type_module,_,hint = qualified.rpartition(".")
        if type_module not in {"","builtins","typing","collections.abc"}:
            return None
        if hint == "Optional":
            return _annotation(node.slice,bindings,attributes)
        if hint in {"list","List","tuple","Tuple","set","Set","Sequence","Iterable","Iterator"}:
            child = node.slice
            if isinstance(child,ast.Tuple):
                if not (hint in {"tuple","Tuple"} and len(child.elts)==2 and
                        isinstance(child.elts[-1],ast.Constant) and child.elts[-1].value is Ellipsis):
                    return None
                child = child.elts[0]
            if item := _annotation(child,bindings,attributes):
                return _Binding(item.target,"sequence")
        return None
    if isinstance(node,ast.BinOp) and isinstance(node.op,ast.BitOr):
        if isinstance(node.right,ast.Constant) and node.right.value is None:
            return _annotation(node.left,bindings,attributes)
        if isinstance(node.left,ast.Constant) and node.left.value is None:
            return _annotation(node.right,bindings,attributes)
        return None
    resolved = _lookup(node,bindings,attributes)
    return _Binding(resolved.target,"instance") if resolved and resolved.kind == "name" else None


_FACTORY_IGNORED_PACKAGES = {"builtins", "typing", "collections"}


def _is_valid_factory_target(target, non_classes=None):
    if not target:
        return False
    if target.split(".", 1)[0] in _FACTORY_IGNORED_PACKAGES:
        return False
    if non_classes and target in non_classes:
        return False
    return True


def _is_generator(node):
    stack = list(node.body)
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.Yield, ast.YieldFrom)):
            return True
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(ast.iter_child_nodes(cur))
    return False


def _irrefutable_case(case):
    if case.guard is not None:
        return False
    pattern = case.pattern
    while isinstance(pattern, ast.MatchAs) and pattern.pattern is not None:
        pattern = pattern.pattern
    return isinstance(pattern, ast.MatchAs) and pattern.pattern is None


def _stmt_always_returns(stmt):
    if isinstance(stmt, (ast.Return, ast.Raise)):
        return True
    if isinstance(stmt, ast.If):
        return bool(stmt.orelse) and _always_returns(stmt.body) and _always_returns(stmt.orelse)
    if isinstance(stmt, (ast.Try, ast.TryStar)):
        if stmt.finalbody and _always_returns(stmt.finalbody):
            return True
        body_or_else = _always_returns(stmt.body) or (bool(stmt.orelse) and _always_returns(stmt.orelse))
        return body_or_else and all(_always_returns(h.body) for h in stmt.handlers)
    if isinstance(stmt, ast.Match):
        return (
            bool(stmt.cases)
            and any(_irrefutable_case(c) for c in stmt.cases)
            and all(_always_returns(c.body) for c in stmt.cases)
        )
    return False


def _always_returns(stmts):
    return any(_stmt_always_returns(stmt) for stmt in stmts)


def _value(node, bindings, attributes, *, factories=None, non_classes=None):
    if isinstance(node,ast.Call):
        if (binding := _lookup(node.func,bindings,attributes)) and binding.kind == "name":
            if factories and binding.target in factories:
                factory_target, is_async = factories[binding.target]
                return None if is_async else _Binding(factory_target,"instance")
            if non_classes and binding.target in non_classes:
                return None
            return _Binding(binding.target,"instance")
        return None
    if isinstance(node,ast.Await):
        inner = node.value
        if isinstance(inner,ast.Call) and (binding := _lookup(inner.func,bindings,attributes)) and binding.kind == "name":
            if factories and binding.target in factories:
                factory_target, is_async = factories[binding.target]
                return _Binding(factory_target,"instance") if is_async else None
        return None
    if isinstance(node,ast.BoolOp) and isinstance(node.op,ast.Or):
        values = [_value(item,bindings,attributes,factories=factories,non_classes=non_classes) for item in node.values]
        if values and values[0] and all(value == values[0] for value in values):
            return values[0]
        return None
    return _lookup(node,bindings,attributes)


def _arguments(node):
    args = node.args
    return [*args.posonlyargs,*args.args,*args.kwonlyargs,
            *(value for value in (args.vararg,args.kwarg) if value)]


class _Collector(ast.NodeVisitor):
    def __init__(self, source, path, root, tree):
        self.path,self.root = path,root
        self.lines = io.StringIO(source,newline="").readlines()
        self.module = _module(path,root)
        self.package = self.module if path.name == "__init__.py" else self.module.rpartition(".")[0]
        self.parents = {child:parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        self.scope = []
        self.functions = []
        self.definitions = {}
        self.module_calls = []
        self.classes = {}
        self.attributes = {}
        self.current = None
        self.result_uses = None
        self.class_id = None
        self._return_values = None
        self.bindings = {}
        self.def_counts, self.non_class_defs = self._scan_defs(tree)
        self.duplicate_ids = {identity for identity, count in self.def_counts.items() if count > 1}
        self.factories = {}
        self.global_bindings = self._globals(tree.body)
        self._prescan_factories(tree.body)
        if self.factories:
            self.global_bindings = self._globals(tree.body)
        self.exports = {f"{self.module}.{name}":binding.target for name,binding in self.global_bindings.items()
                        if binding and binding.kind=="name" and binding.target!=f"{self.module}.{name}"}
        self.visit(tree)

    def _scan_defs(self, tree):
        counts = {}
        non_classes = set()
        scope = []

        def scan(node):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                identity = ".".join((self.module, *scope, node.name))
                counts[identity] = counts.get(identity, 0) + 1
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    non_classes.add(identity)
                scope.append(node.name)
                for child in node.body:
                    scan(child)
                scope.pop()
                return
            if isinstance(node, ast.Lambda):
                return
            for child in ast.iter_child_nodes(node):
                scan(child)

        scan(tree)
        return counts, non_classes

    def _annotated_factory_target(self, node, bindings):
        if node.returns is None:
            return None
        ann = _annotation(node.returns, bindings, self.attributes)
        if ann and ann.kind == "instance" and _is_valid_factory_target(ann.target, self.non_class_defs):
            return ann.target
        return None

    def _prescan_factories(self, statements):
        for stmt in statements:
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            identity = f"{self.module}.{stmt.name}"
            if (
                identity in self.duplicate_ids
                or _is_generator(stmt)
                or self.global_bindings.get(stmt.name) != _Binding(identity)
            ):
                continue
            if target := self._annotated_factory_target(stmt, self.global_bindings):
                self.factories[identity] = (target, isinstance(stmt, ast.AsyncFunctionDef))

    def _globals(self, statements):
        bindings = {}
        for stmt in statements:
            if isinstance(stmt,(ast.Import,ast.ImportFrom)):
                if isinstance(stmt,ast.ImportFrom) and any(alias.name=="*" for alias in stmt.names):
                    bindings.update(dict.fromkeys(bindings))
                bindings.update(_import_bindings(stmt,self.package))
            elif isinstance(stmt,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                bindings[stmt.name] = _Binding(f"{self.module}.{stmt.name}")
            elif isinstance(stmt,ast.Assign) and all(isinstance(t,ast.Name) for t in stmt.targets):
                value = _value(stmt.value,bindings,self.attributes,factories=self.factories,non_classes=self.non_class_defs)
                bindings.update({target.id:value for target in stmt.targets})
            else:
                names = _Locals()
                names.visit(stmt)
                bindings.update(dict.fromkeys(names.names))
        return bindings

    def visit_Import(self,node):
        if isinstance(node,ast.ImportFrom) and any(alias.name=="*" for alias in node.names):
            self.bindings.update(dict.fromkeys(self.bindings))
        self.bindings.update(_import_bindings(node,self.package))

    visit_ImportFrom = visit_Import

    def _assign(self,target,value):
        if isinstance(target,ast.Name):
            self.bindings[target.id] = value
            for key in list(self.bindings):
                if key.startswith(f"{target.id}."):
                    self.bindings.pop(key)
        elif isinstance(target,ast.Attribute) and (expression := _name(target)) and "." in expression:
            self.bindings[expression] = value
        elif isinstance(target,(ast.List,ast.Tuple)):
            for child in target.elts:
                self._assign(child,None)

    def _eval_value(self, node, bindings=None):
        return _value(
            node,
            self.bindings if bindings is None else bindings,
            self.attributes,
            factories=self.factories,
            non_classes=self.non_class_defs,
        )

    def visit_Assign(self,node):
        self.visit(node.value)
        value = self._eval_value(node.value)
        for target in node.targets:
            self._assign(target,value)

    def visit_AnnAssign(self,node):
        if node.value:
            self.visit(node.value)
            self._assign(node.target,_annotation(node.annotation,self.bindings,self.attributes)
                         or self._eval_value(node.value))

    def visit_NamedExpr(self,node):
        self.visit(node.value)
        self._assign(node.target,self._eval_value(node.value))

    def visit_AugAssign(self,node):
        self.visit(node.value)
        self._assign(node.target,None)

    def visit_Delete(self,node):
        for target in node.targets:
            self._assign(target,None)

    def _class_attributes(self,node,identity):
        attrs = {}
        bindings = self.global_bindings | self.bindings | {node.name:_Binding(identity)}
        for stmt in node.body:
            if isinstance(stmt,ast.AnnAssign) and isinstance(stmt.target,ast.Name):
                if field := _annotation(stmt.annotation,bindings,self.attributes):
                    attrs[stmt.target.id] = field
            if isinstance(stmt,ast.FunctionDef) and stmt.name=="__init__":
                args = _arguments(stmt)
                if not args:
                    continue
                receiver = args[0].arg
                locals_ = bindings | {arg.arg:_annotation(arg.annotation,bindings,self.attributes) for arg in args}
                for assignment in stmt.body:
                    if isinstance(assignment,(ast.Assign,ast.AnnAssign)):
                        targets = assignment.targets if isinstance(assignment,ast.Assign) else [assignment.target]
                        for target in targets:
                            if isinstance(target,ast.Attribute) and isinstance(target.value,ast.Name) and target.value.id==receiver:
                                value = (_annotation(assignment.annotation,locals_,self.attributes)
                                         if isinstance(assignment,ast.AnnAssign) else None)
                                attrs[target.attr] = value or self._eval_value(assignment.value, locals_)
        self.attributes[identity] = {key:value for key,value in attrs.items() if value}

    def visit_ClassDef(self,node):
        identity = ".".join((self.module,*self.scope,node.name))
        self.classes[identity] = [b.target if (b := _lookup(base,self.bindings,self.attributes)) and b.kind=="name"
                                  else ("builtins.object" if isinstance(base,ast.Name) and base.id=="object" and "object" not in self.bindings else None)
                                  for base in node.bases]
        self._class_attributes(node,identity)
        self.bindings[node.name] = _Binding(identity)
        old_class,old_bindings,old_current = self.class_id,self.bindings,self.current
        self.class_id,self.bindings,self.current = identity,self.bindings.copy(),None
        self.scope.append(node.name)
        for stmt in node.body:
            self.visit(stmt)
        self.scope.pop()
        self.class_id,self.bindings,self.current = old_class,old_bindings,old_current

    def _source_segment(self,node):
        lines = self.lines[node.lineno-1:node.end_lineno]
        if len(lines)==1:
            return lines[0].encode()[node.col_offset:node.end_col_offset].decode()
        return (lines[0].encode()[node.col_offset:].decode()+"".join(lines[1:-1])+
                lines[-1].encode()[:node.end_col_offset].decode())

    def visit_FunctionDef(self,node):
        identity = ".".join((self.module,*self.scope,node.name))
        class_id = self.class_id
        function = {
            "id":identity,"name":node.name,"qualname":".".join((*self.scope,node.name)),"module":self.module,
            "file":str(self.path),"rel_file":self.path.relative_to(self.root).as_posix(),
            "start_line":node.lineno,"end_line":node.end_lineno or node.lineno,
            "docstring":ast.get_docstring(node,clean=True),"source":self._source_segment(node),
            "ast_hash":compute_ast_hash(node),"parameters":_extract_params(node),"return_type":_extract_return_type(node),
            "decorators":_extract_decorators(node),"is_async":isinstance(node,ast.AsyncFunctionDef),
            "calls":[],"call_sites":[],"class_name":self.scope[-1] if class_id else None,
        }
        self.bindings[node.name] = _Binding(identity)
        old_bindings,old_current,old_uses,old_returns = self.bindings,self.current,self.result_uses,self._return_values
        outer = self.global_bindings if old_current is None or class_id else old_bindings
        local_names = _Locals()
        for stmt in node.body:
            local_names.visit(stmt)
        self.bindings = outer | dict.fromkeys(local_names.names | local_names.external)
        args = _arguments(node)
        self.bindings.update({arg.arg:_annotation(arg.annotation,outer,self.attributes) for arg in args})
        positional = node.args.posonlyargs+node.args.args
        if class_id and positional and "staticmethod" not in function["decorators"]:
            self.bindings[positional[0].arg] = _Binding(class_id,"instance")
        self.scope.append(node.name)
        self.current,self.class_id = function,None
        self._return_values = []
        self.result_uses = _ResultUses(arg.arg for arg in args)
        for stmt in node.body:
            self.result_uses.visit(stmt)
        self.result_uses.trace_returns()
        for stmt in node.body:
            self.visit(stmt)
        if (
            identity not in self.duplicate_ids
            and not _is_generator(node)
            and (class_id is None or "staticmethod" in function["decorators"])
        ):
            proven_target = None
            if node.returns is not None:
                proven_target = self._annotated_factory_target(node, outer)
            elif _always_returns(node.body) and self._return_values:
                first = self._return_values[0]
                if (
                    first is not None
                    and first.kind == "instance"
                    and all(val == first for val in self._return_values)
                    and _is_valid_factory_target(first.target, self.non_class_defs)
                ):
                    proven_target = first.target
            if proven_target:
                function["_factory_return"] = proven_target
                self.factories[identity] = (proven_target, function["is_async"])
        self.scope.pop()
        self.current,self.class_id,self.bindings,self.result_uses,self._return_values = (
            old_current,class_id,old_bindings,old_uses,old_returns
        )
        self.functions.append(function)
        self.definitions[identity] = node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Return(self,node):
        if self.current is not None and self._return_values is not None:
            if node.value is None:
                self._return_values.append(None)
            else:
                self.visit(node.value)
                self._return_values.append(self._eval_value(node.value))
        elif node.value is not None:
            self.visit(node.value)

    def _branches(self,*blocks):
        outer = self.bindings
        branches = []
        for block in blocks:
            self.bindings = outer.copy()
            for node in block:
                self.visit(node)
            branches.append(self.bindings)
        self.bindings = outer
        for name in set().union(*(branch for branch in branches)):
            first = branches[0].get(name)
            outer[name] = first if all(branch.get(name)==first for branch in branches) else None

    def visit_If(self,node):
        self.visit(node.test)
        self._branches(node.body,node.orelse)

    def _loop_bindings(self,body):
        outer = self.bindings.copy()
        names = _Locals()
        for stmt in body:
            names.visit(stmt)
        self.bindings.update(dict.fromkeys(names.names))
        return outer

    def visit_While(self,node):
        self._loop_bindings(node.body)
        self.visit(node.test)
        self._branches(node.body,node.orelse,[])

    def _bind_iteration(self,target,iterator):
        value = _lookup(iterator,self.bindings,self.attributes)
        self._assign(target,_Binding(value.target,"instance") if value and value.kind=="sequence" else None)

    def visit_For(self,node):
        self.visit(node.iter)
        outer = self._loop_bindings(node.body)
        self._bind_iteration(node.target,node.iter)
        for stmt in node.body:
            self.visit(stmt)
        self.bindings = {key:value if outer.get(key)==value else None for key,value in self.bindings.items()}
        self._branches(node.orelse,[])

    visit_AsyncFor = visit_For

    def visit_ListComp(self,node):
        outer,self.bindings = self.bindings,self.bindings.copy()
        for part in node.generators:
            self.visit(part.iter)
            self._bind_iteration(part.target,part.iter)
            for condition in part.ifs:
                self.visit(condition)
        for value in ((node.key,node.value) if isinstance(node,ast.DictComp) else (node.elt,)):
            self.visit(value)
        self.bindings = outer

    visit_SetComp = visit_DictComp = visit_GeneratorExp = visit_ListComp

    def visit_Try(self,node):
        self._branches([*node.body,*node.orelse],*([handler] for handler in node.handlers),[])
        for stmt in node.finalbody:
            self.visit(stmt)

    def visit_ExceptHandler(self,node):
        if node.type:
            self.visit(node.type)
        if node.name:
            self.bindings[node.name] = None
        for stmt in node.body:
            self.visit(stmt)
        if node.name:
            self.bindings[node.name] = None

    visit_TryStar = visit_Try

    def visit_With(self,node):
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars:
                self._assign(item.optional_vars,None)
        for stmt in node.body:
            self.visit(stmt)

    visit_AsyncWith = visit_With

    def visit_Match(self,node):
        self.visit(node.subject)
        self._branches(*([case.pattern,*([case.guard] if case.guard else []),*case.body] for case in node.cases),[])

    def visit_MatchAs(self,node):
        if node.name:
            self.bindings[node.name] = None
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self,node):
        if node.rest:
            self.bindings[node.rest] = None
        self.generic_visit(node)

    def visit_Lambda(self,node):
        # A lambda has its own call scope and is not an indexed function.
        pass

    def _target(self,func):
        if isinstance(func,ast.Attribute):
            owner = (
                self._eval_value(func.value)
                if isinstance(func.value,(ast.Call,ast.Await))
                else _lookup(func.value,self.bindings,self.attributes)
            )
            if owner and owner.kind=="instance":
                return f"{owner.target}.{func.attr}",owner.target,False
            if isinstance(func.value,ast.Call):
                callee = func.value
                if (isinstance(callee.func,ast.Name) and callee.func.id=="super" and "super" not in self.bindings
                        and not (callee.args or callee.keywords) and self.current and self.current["class_name"]):
                    ancestor = self.current["id"].rpartition(".")[0]
                    return f"{ancestor}.{func.attr}",ancestor,True
        binding = _lookup(func,self.bindings,self.attributes)
        return (binding.target,None,False) if binding and binding.kind=="name" else (None,None,False)

    def _usage(self,call_node):
        direct_parent = self.parents.get(call_node)
        awaited = isinstance(direct_parent,ast.Await) and direct_parent.value is call_node
        keys = []
        node,parent = call_node,direct_parent
        while parent is not None:
            if isinstance(parent,ast.Subscript) and parent.value is node and isinstance(parent.slice,ast.Constant) and isinstance(parent.slice.value,str):
                keys.append(parent.slice.value)
            if isinstance(parent,ast.Return):
                forwarded = parent.value is call_node or (
                    isinstance(parent.value,ast.Await) and parent.value.value is call_node
                )
                return "return",sorted(set(keys)),awaited,("forwarded" if forwarded else None)
            if isinstance(parent,ast.stmt):
                direct_value = isinstance(parent,(ast.Expr,ast.Assign,ast.AnnAssign)) and (
                    parent.value is call_node or (isinstance(parent.value,ast.Await) and parent.value.value is call_node)
                )
                if self.result_uses and isinstance(parent,(ast.Assign,ast.AnnAssign)) and parent.value is node:
                    targets = parent.targets if isinstance(parent,ast.Assign) else [parent.target]
                    names = [target.id for target in targets if isinstance(target,ast.Name)
                             and self.result_uses.writes.get(target.id)==1]
                    for name in names:
                        keys.extend(key for line,key in self.result_uses.reads.get(name,[]) if line>parent.lineno)
                    if self.result_uses.returned.intersection(names):
                        forwarded = (
                            direct_value
                            and all(isinstance(target,ast.Name) for target in targets)
                            and self.result_uses.is_forwarded(parent,names)
                        )
                        return "return",sorted(set(keys)),awaited,("forwarded" if forwarded else None)
                usage = "effect" if isinstance(parent,ast.Expr) and direct_value else "value"
                return usage,sorted(set(keys)),awaited,None
            node,parent = parent,self.parents.get(parent)
        return "value",sorted(set(keys)),awaited,None

    def visit_Call(self,node):
        target,receiver,super_call = self._target(node.func)
        expression = ast.unparse(node.func)
        usage,keys,awaited,delivery = self._usage(node)
        candidates = [target] if target else []
        if target and not receiver:
            candidates.append(f"{target}.__init__")
        site = {
            "expression":expression,"line":node.lineno,"column":node.col_offset,
            "fingerprint":compute_ast_hash(node),"candidates":candidates,"target":target,
            "receiver":receiver,"super_call":super_call,"keywords":[x.arg for x in node.keywords if x.arg is not None],
            "positional_count":len(node.args),"starred":any(isinstance(arg,ast.Starred) for arg in node.args)
            or any(item.arg is None for item in node.keywords),"result_keys":keys,"usage":usage,"awaited":awaited,
        }
        if delivery:
            site["delivery"] = delivery
        if self.current is None:
            self.module_calls.append(site)
        else:
            self.current["calls"].append(expression)
            self.current["call_sites"].append(site)
        self.generic_visit(node)


def _normalize_source_paths(path: str | Path, root: str | Path | None = None) -> tuple[Path, Path]:
    raw_path = os.fspath(path)
    if not raw_path or "\x00" in raw_path:
        raise ValueError("Source path must not be empty")

    if root is None:
        if os.path.isabs(raw_path):
            norm_path = Path(os.path.normpath(raw_path))
            if norm_path == norm_path.parent:
                raise ValueError(f"Invalid source path: {path}")
            return norm_path, norm_path.parent
        rel_str = posixpath.normpath(raw_path.replace("\\", "/"))
        if rel_str in {"", "."} or rel_str == ".." or rel_str.startswith("../"):
            raise ValueError(f"Source path escapes root: {path}")
        return Path(rel_str), Path(".")

    raw_root = os.fspath(root)
    if not raw_root or "\x00" in raw_root:
        raise ValueError("Root path must not be empty")
    path_arg = raw_path if os.path.isabs(raw_path) else raw_path.replace("\\", "/")
    if os.path.isabs(raw_root) and os.path.isabs(path_arg):
        norm_root = Path(os.path.normpath(raw_root))
        norm_path = Path(os.path.normpath(path_arg))
    elif os.path.isabs(raw_root) or not os.path.isabs(path_arg):
        norm_root = Path(os.path.normpath(raw_root))
        norm_path = Path(os.path.normpath(os.path.join(norm_root, path_arg)))
    else:
        norm_root = Path(os.path.abspath(raw_root))
        norm_path = Path(os.path.normpath(path_arg))

    rel = norm_path.relative_to(norm_root)
    if not rel.parts or rel == Path(".") or ".." in rel.parts:
        raise ValueError(f"Invalid source path relative to root: {path}")
    return norm_path, norm_root


def analyze_source(source: str, path: str | Path, root: str | Path | None = None) -> dict[str,Any]:
    """Parse one source file without executing it."""
    norm_path, norm_root = _normalize_source_paths(path, root)
    tree = ast.parse(source,filename=str(norm_path),type_comments=True)
    collector = _Collector(source,norm_path,norm_root,tree)
    for function in collector.functions:
        function["_classes"] = collector.classes
        function["_exports"] = collector.exports
    return {"functions":collector.functions,"module_calls":collector.module_calls,"classes":collector.classes,
            "exports":collector.exports,"tree":tree,"definitions":collector.definitions}


def parse_source(source: str, path: str | Path, root: str | Path | None = None) -> list[dict[str,Any]]:
    return analyze_source(source,path,root)["functions"]


def _reject_symlink_parts(start: Path, parts: tuple[str, ...], *, check_only_below: Path | None = None) -> None:
    cur = start
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            cur = cur.parent
            continue
        cur = cur / part
        if (check_only_below is None or (cur != check_only_below and cur.is_relative_to(check_only_below))) and cur.is_symlink():
            raise ValueError(f"Symlink component rejected: {cur}")


def _validated_repo_file(filepath: str | Path, root_dir: str | Path) -> tuple[Path, Path, Path]:
    """Verify filepath stays inside root_dir with no symlinks below root_dir."""
    raw_file = os.fspath(filepath)
    raw_root = os.fspath(root_dir)
    if not raw_file or "\x00" in raw_file or not raw_root or "\x00" in raw_root:
        raise ValueError("Invalid file or root path")
    root_path = Path(root_dir)
    root_resolved = root_path.resolve()
    root_lex = Path(os.path.normpath(os.path.abspath(root_path)))
    fp = Path(raw_file)

    if fp.is_absolute():
        candidate = fp
        cand_lex = Path(os.path.normpath(raw_file))
        base = next((b for b in (root_lex, root_resolved) if cand_lex.is_relative_to(b)), None)
        if base is None:
            raise ValueError(f"Path outside root: {filepath}")
        rel_lex = cand_lex.relative_to(base)
        if rel_lex == Path(".") or ".." in rel_lex.parts:
            raise ValueError(f"Path outside root: {filepath}")
        _reject_symlink_parts(base, rel_lex.parts)
        if ".." in fp.parts:
            _reject_symlink_parts(Path(fp.anchor), fp.parts[1:], check_only_below=base)
    else:
        rel_raw = raw_file.replace("\\", "/")
        fp_rel = Path(rel_raw)
        if fp_rel.is_absolute():
            raise ValueError(f"Path outside root: {filepath}")
        candidate = root_path / fp_rel
        _reject_symlink_parts(root_path, fp_rel.parts)
        cand_lex = Path(os.path.normpath(os.path.join(root_lex, rel_raw)))
        rel_lex = cand_lex.relative_to(root_lex)
        if rel_lex == Path(".") or ".." in rel_lex.parts:
            raise ValueError(f"Path escapes root: {filepath}")
        _reject_symlink_parts(root_path, rel_lex.parts)

    cand_resolved = candidate.resolve()
    if cand_resolved == root_resolved or not cand_resolved.is_relative_to(root_resolved):
        raise ValueError(f"Resolved path escapes root: {filepath}")
    return candidate, rel_lex, root_resolved


def analyze_file(filepath: str | Path, root_dir: str | Path | None = None) -> dict[str,Any] | None:
    try:
        if root_dir is not None:
            candidate, rel_lex, root_resolved = _validated_repo_file(filepath, root_dir)
            source = candidate.read_text(encoding="utf-8")
            return analyze_source(source, rel_lex, root_resolved)
        raw_file = os.fspath(filepath)
        if not raw_file or "\x00" in raw_file:
            raise ValueError("Invalid file path")
        fp = Path(raw_file)
        if fp.is_absolute():
            norm_path = Path(os.path.normpath(raw_file))
            if fp.is_symlink() or norm_path.is_symlink():
                raise ValueError(f"Symlink file rejected: {filepath}")
            return analyze_source(norm_path.read_text(encoding="utf-8"), norm_path, None)
        rel_raw = raw_file.replace("\\", "/")
        rel_fp = Path(rel_raw)
        if rel_fp.is_absolute():
            raise ValueError(f"Invalid relative file path: {filepath}")
        _reject_symlink_parts(Path("."), rel_fp.parts)
        norm_path, _ = _normalize_source_paths(rel_raw, None)
        return analyze_source(norm_path.read_text(encoding="utf-8"), raw_file, None)
    except (OSError,UnicodeDecodeError,SyntaxError,ValueError,RuntimeError) as exc:
        logger.warning("Skipping %s: %s",filepath,type(exc).__name__)
        return None


def parse_file(filepath: str | Path, root_dir: str | Path | None = None) -> list[dict[str,Any]]:
    analysis = analyze_file(filepath,root_dir)
    return analysis["functions"] if analysis else []


def _merge_exports(exports: dict[str, str | None], incoming: dict[str, str | None]) -> None:
    for key, target in incoming.items():
        if key not in exports:
            exports[key] = target
        elif exports[key] != target:
            exports[key] = None


def build_registry(functions: list[dict[str,Any]], *, modules=()) -> dict[str,Any]:
    by_name, by_id = {}, {}
    classes, exports = {}, {}
    for item in modules:
        classes.update(item["classes"])
        _merge_exports(exports,item["exports"])
    for item in functions:
        by_name.setdefault(item["name"],[]).append(item)
        by_id.setdefault(item["id"],[]).append(item)
        classes.update(item.get("_classes",{}))
        _merge_exports(exports,item.get("_exports",{}))
    unique = {key:items[0] for key,items in by_id.items() if len(items)==1}
    factories = {
        key:item["_factory_return"]
        for key,item in unique.items()
        if item.get("_factory_return") and not item.get("is_async")
    }
    return {"by_id":unique,"by_qualified":unique,"by_name":by_name,
            "classes":classes,"exports":exports,"factories":factories,"mro":{}}


def _expand(target, exports):
    visited = set()
    while target and target not in visited:
        visited.add(target)
        parts = target.split(".")
        for size in range(len(parts),0,-1):
            prefix = ".".join(parts[:size])
            if prefix in exports:
                replacement = exports[prefix]
                if not replacement:
                    return None
                target = ".".join((replacement,*parts[size:]))
                break
        else:
            return target
        if len(visited)>=24:
            break
    return None


def _mro(identity,registry,active=frozenset()):
    if identity == "builtins.object":
        return [identity]
    if len(active)>=64 or identity in active or identity not in registry["classes"]:
        return None
    cache = registry["mro"]
    if identity in cache:
        return cache[identity]
    bases = [_expand(base,registry["exports"]) for base in registry["classes"][identity]] or ["builtins.object"]
    sequences = [_mro(base,registry,active|{identity}) for base in bases]
    if (len(set(bases))!=len(bases) or any(seq is None for seq in sequences)):
        cache[identity] = None
        return None
    sequences = [list(seq) for seq in sequences]+[bases]
    result = [identity]
    while sequences := [seq for seq in sequences if seq]:
        candidate = next((seq[0] for seq in sequences if all(seq[0] not in other[1:] for other in sequences)),None)
        if candidate is None or len(result)>=256:
            cache[identity] = None
            return None
        result.append(candidate)
        sequences = [seq[1:] if seq[0]==candidate else seq for seq in sequences]
    cache[identity] = result
    return result


def _method(receiver,member,registry,*,super_call=False):
    if receiver not in registry["classes"]:
        return None,None
    identities = registry["by_id"]
    if not super_call and (direct := identities.get(f"{receiver}.{member}")):
        return direct,"qualified"
    lineage = _mro(receiver,registry) or []
    for ancestor in lineage[1:]:
        if inherited := identities.get(f"{ancestor}.{member}"):
            return inherited,"inherited"
    return None,None


def _resolve_receiver(receiver: str | None, registry: dict[str, Any]) -> str | None:
    seen: set[str] = set()
    factories = registry.get("factories", {})
    classes = registry["classes"]
    exports = registry["exports"]
    for _ in range(8):
        if not receiver or receiver in seen:
            return None
        seen.add(receiver)
        if receiver in classes:
            return receiver
        target = factories.get(receiver)
        if not target:
            return None
        receiver = _expand(target, exports)
    if receiver and receiver not in seen and receiver in classes:
        return receiver
    return None


def resolve_call(site, registry):
    target = _expand(site.get("target"),registry["exports"])
    if not target:
        return None,None
    if site.get("receiver"):
        receiver = _resolve_receiver(_expand(site.get("receiver"),registry["exports"]),registry)
        if not receiver:
            return None,None
        return _method(receiver,target.rsplit(".",1)[-1],registry,super_call=site["super_call"])
    if target in registry["classes"]:
        return _method(target,"__init__",registry)
    if direct := registry["by_id"].get(target):
        return direct,"qualified"
    parent,_,member = target.rpartition(".")
    if parent in registry["classes"]:
        return _method(parent,member,registry)
    return None,None


_MAX_ALIASES_PER_SYMBOL = 64


def resolve_aliases(
    functions: list[dict[str, Any]],
    registry: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """Return bounded, statically proven alias names for unambiguous indexed functions."""
    registry = registry or build_registry(functions)
    by_id: dict[str, dict[str, Any]] = registry["by_id"]
    classes: dict[str, list[str | None]] = registry["classes"]
    exports: dict[str, str | None] = registry["exports"]

    all_symbol_ids: set[str] = {item["id"] for item in functions if item.get("id")} | set(by_id)
    defined_modules: set[str] = {item["module"] for item in functions if item.get("module")}
    for cls_id in classes:
        prefix = cls_id.rpartition(".")[0]
        while prefix and prefix in classes:
            prefix = prefix.rpartition(".")[0]
        if prefix:
            defined_modules.add(prefix)

    symbols_by_module: dict[str, list[dict[str, Any]]] = {}
    for item in by_id.values():
        mod = item.get("module")
        if not mod:
            continue
        owner = item["id"].rpartition(".")[0]
        while owner in classes:
            owner = owner.rpartition(".")[0]
        if owner == mod:
            symbols_by_module.setdefault(mod, []).append(item)

    defined_members: dict[str, set[str]] = {}
    unique_methods: dict[str, dict[str, str]] = {}
    for sym_id in all_symbol_ids:
        owner, _, member = sym_id.rpartition(".")
        if owner in classes and member:
            defined_members.setdefault(owner, set()).add(member)
            if owner_fn := by_id.get(sym_id):
                unique_methods.setdefault(owner, {})[member] = owner_fn["id"]

    blocked_aliases: set[str] = all_symbol_ids | set(classes) | defined_modules
    claimed_targets: dict[str, set[str]] = {}

    def offer(alias: str, target_id: str) -> None:
        if not alias or alias in blocked_aliases or alias == target_id:
            return
        if alias in exports:
            expanded = _expand(alias, exports)
            if expanded != target_id:
                claimed_targets.setdefault(alias, set()).update((target_id, expanded or "<ambiguous>"))
                return
        claimed_targets.setdefault(alias, set()).add(target_id)

    def resolved_class_methods(cls_id: str) -> dict[str, str]:
        lineage = _mro(cls_id, registry)
        if lineage is None:
            return dict(unique_methods.get(cls_id, {}))
        resolved: dict[str, str] = {}
        seen_members: set[str] = set()
        for ancestor in lineage:
            if ancestor == "builtins.object":
                continue
            for member in defined_members.get(ancestor, ()):
                if member in seen_members:
                    continue
                seen_members.add(member)
                if fn_id := unique_methods.get(ancestor, {}).get(member):
                    resolved[member] = fn_id
        return resolved

    for alias, raw_target in exports.items():
        if raw_target is None:
            claimed_targets.setdefault(alias, set()).add("<ambiguous>")
            continue
        target = _expand(alias, exports)
        if not target:
            claimed_targets.setdefault(alias, set()).add("<ambiguous>")
            continue
        if target in by_id:
            offer(alias, target)
            continue
        if target in classes:
            for member, fn_id in resolved_class_methods(target).items():
                offer(f"{alias}.{member}", fn_id)
            continue
        if target in defined_modules:
            if alias == target or alias.startswith(f"{target}.") or target.startswith(f"{alias}."):
                continue
            for fn in symbols_by_module.get(target, ()):
                if qualname := fn.get("qualname"):
                    offer(f"{alias}.{qualname}", fn["id"])

    for cls_id in classes:
        lineage = _mro(cls_id, registry)
        if lineage is None:
            continue
        seen_members = set(defined_members.get(cls_id, ()))
        for ancestor in lineage[1:]:
            if ancestor == "builtins.object":
                continue
            for member in defined_members.get(ancestor, ()):
                if member in seen_members:
                    continue
                seen_members.add(member)
                if fn_id := unique_methods.get(ancestor, {}).get(member):
                    candidate = f"{cls_id}.{member}"
                    if candidate in exports:
                        continue
                    offer(candidate, fn_id)

    aliases_by_fn: dict[str, list[str]] = {fn_id: [] for fn_id in by_id}
    for alias, targets in claimed_targets.items():
        if len(targets) == 1:
            target_id = next(iter(targets))
            if target_id in aliases_by_fn and alias != target_id:
                aliases_by_fn[target_id].append(alias)

    return {
        fn_id: sorted(set(aliases))[:_MAX_ALIASES_PER_SYMBOL]
        for fn_id, aliases in aliases_by_fn.items()
    }


def build_global_graph(functions: list[dict[str,Any]], registry: dict[str,Any] | None = None) -> list[dict[str,Any]]:
    registry, edges, seen = registry or build_registry(functions), [], set()
    for caller in functions:
        for site in caller.get("call_sites",[]):
            callee,confidence = resolve_call(site,registry)
            if not callee or "property" in callee.get("decorators",[]):
                continue
            key = (caller["id"],callee["id"],site["line"],site["column"])
            if key not in seen:
                seen.add(key)
                edge = {
                    "from":caller["id"],"from_file":caller["file"],"to":callee["id"],"to_file":callee["file"],
                    "call":site["expression"],"confidence":confidence,
                    **{name:site[name] for name in ("line","column","keywords","positional_count","starred",
                                                   "result_keys","usage","awaited")},
                }
                if "delivery" in site:
                    edge["delivery"] = site["delivery"]
                edges.append(edge)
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
            response = post_fn(URL, headers={"x-goog-api-key": API_KEY, "Content-Type": "application/json"}, json=payload, timeout=30)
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
            logger.warning("Docstring generation attempt %s/%s failed (%s)", attempt + 1, max_attempts, type(exc).__name__)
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
    modules = [analysis for path in files if (analysis := analyze_file(path,root))]
    functions = [function for analysis in modules for function in analysis["functions"]]
    if generate_missing_docstrings:
        enrich_docstrings(functions)
    edges = build_global_graph(functions,build_registry(functions,modules=modules))
    for function in functions:
        for key in ("source", "call_sites", "_classes", "_exports", "_factory_return"):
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
