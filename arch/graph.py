"""Generate a project-local Python function call graph with optional LLM docstrings."""
from __future__ import annotations
import argparse, ast, hashlib, io, json, logging, os, time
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


class _ResultUses(_Locals):
    def __init__(self):
        super().__init__()
        self.writes = {}
        self.reads = {}
        self.returned = set()
        self.assignments = {}
        self.return_sites = []

    def visit_Name(self,node):
        if isinstance(node.ctx,(ast.Store,ast.Del)):
            self.writes[node.id] = self.writes.get(node.id,0)+1

    def visit_Subscript(self,node):
        if (isinstance(node.ctx,ast.Load) and isinstance(node.value,ast.Name)
                and isinstance(node.slice,ast.Constant) and isinstance(node.slice.value,str)):
            self.reads.setdefault(node.value.id,[]).append((node.lineno,node.slice.value))
        self.generic_visit(node)

    def _record_assignment(self,targets,value,line):
        if value is not None:
            reads = _read_names(value)
            for target in targets:
                if isinstance(target,ast.Name):
                    self.assignments[target.id] = (line,reads)

    def visit_Assign(self,node):
        self._record_assignment(node.targets,node.value,node.lineno)
        self.generic_visit(node)

    def visit_AnnAssign(self,node):
        self._record_assignment([node.target],node.value,node.lineno)
        self.generic_visit(node)

    def visit_Return(self,node):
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


def _value(node, bindings, attributes):
    if isinstance(node,ast.Call):
        if (binding := _lookup(node.func,bindings,attributes)) and binding.kind == "name":
            return _Binding(binding.target,"instance")
    if isinstance(node,ast.BoolOp) and isinstance(node.op,ast.Or):
        values = [_value(item,bindings,attributes) for item in node.values]
        if values and values[0] and all(value == values[0] for value in values):
            return values[0]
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
        self.bindings = {}
        self.global_bindings = self._globals(tree.body)
        self.exports = {f"{self.module}.{name}":binding.target for name,binding in self.global_bindings.items()
                        if binding and binding.kind=="name" and binding.target!=f"{self.module}.{name}"}
        self.visit(tree)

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
                value = _value(stmt.value,bindings,self.attributes)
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

    def visit_Assign(self,node):
        self.visit(node.value)
        value = _value(node.value,self.bindings,self.attributes)
        for target in node.targets:
            self._assign(target,value)

    def visit_AnnAssign(self,node):
        if node.value:
            self.visit(node.value)
            self._assign(node.target,_annotation(node.annotation,self.bindings,self.attributes)
                         or _value(node.value,self.bindings,self.attributes))

    def visit_NamedExpr(self,node):
        self.visit(node.value)
        self._assign(node.target,_value(node.value,self.bindings,self.attributes))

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
                                attrs[target.attr] = value or _value(assignment.value,locals_,self.attributes)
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
        old_bindings,old_current,old_uses = self.bindings,self.current,self.result_uses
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
        self.result_uses = _ResultUses()
        for stmt in node.body:
            self.result_uses.visit(stmt)
        self.result_uses.trace_returns()
        for stmt in node.body:
            self.visit(stmt)
        self.scope.pop()
        self.current,self.class_id,self.bindings,self.result_uses = old_current,class_id,old_bindings,old_uses
        self.functions.append(function)
        self.definitions[identity] = node

    visit_AsyncFunctionDef = visit_FunctionDef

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
            owner = _value(func.value,self.bindings,self.attributes) if isinstance(func.value,ast.Call) else _lookup(func.value,self.bindings,self.attributes)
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

    def _usage(self,node):
        parent = self.parents.get(node)
        keys = []
        awaited = False
        while parent is not None:
            if isinstance(parent,ast.Subscript) and parent.value is node and isinstance(parent.slice,ast.Constant) and isinstance(parent.slice.value,str):
                keys.append(parent.slice.value)
            if isinstance(parent,ast.Await) and parent.value is node:
                awaited = True
            if isinstance(parent,ast.Return):
                return "return",keys,awaited
            if isinstance(parent,ast.stmt):
                if self.result_uses and isinstance(parent,(ast.Assign,ast.AnnAssign)) and parent.value is node:
                    targets = parent.targets if isinstance(parent,ast.Assign) else [parent.target]
                    names = [target.id for target in targets if isinstance(target,ast.Name)
                             and self.result_uses.writes.get(target.id)==1]
                    for name in names:
                        keys.extend(key for line,key in self.result_uses.reads.get(name,[]) if line>parent.lineno)
                    if self.result_uses.returned.intersection(names):
                        return "return",sorted(set(keys)),awaited
                return ("effect" if isinstance(parent,ast.Expr) else "value"),sorted(set(keys)),awaited
            node,parent = parent,self.parents.get(parent)
        return "value",keys,awaited

    def visit_Call(self,node):
        target,receiver,super_call = self._target(node.func)
        expression = ast.unparse(node.func)
        usage,keys,awaited = self._usage(node)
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
        if self.current is None:
            self.module_calls.append(site)
        else:
            self.current["calls"].append(expression)
            self.current["call_sites"].append(site)
        self.generic_visit(node)


def analyze_source(source: str, path: str | Path, root: str | Path | None = None) -> dict[str,Any]:
    """Parse one source file without executing it."""
    path = Path(path)
    root = Path(root) if root is not None else (Path.cwd() if not path.is_absolute() else path.parent)
    path = path.resolve() if path.is_absolute() else (root/path).resolve()
    root = root.resolve()
    tree = ast.parse(source,filename=str(path),type_comments=True)
    collector = _Collector(source,path,root,tree)
    for function in collector.functions:
        function["_classes"] = collector.classes
        function["_exports"] = collector.exports
    return {"functions":collector.functions,"module_calls":collector.module_calls,"classes":collector.classes,
            "exports":collector.exports,"tree":tree,"definitions":collector.definitions}


def parse_source(source: str, path: str | Path, root: str | Path | None = None) -> list[dict[str,Any]]:
    return analyze_source(source,path,root)["functions"]


def analyze_file(filepath: str | Path, root_dir: str | Path | None = None) -> dict[str,Any] | None:
    path = Path(filepath).resolve()
    try:
        return analyze_source(path.read_text(encoding="utf-8"),path,root_dir)
    except (OSError,UnicodeDecodeError,SyntaxError) as exc:
        logger.warning("Skipping %s: %s",path,type(exc).__name__)
        return None


def parse_file(filepath: str | Path, root_dir: str | Path | None = None) -> list[dict[str,Any]]:
    analysis = analyze_file(filepath,root_dir)
    return analysis["functions"] if analysis else []


def build_registry(functions: list[dict[str,Any]], *, modules=()) -> dict[str,Any]:
    by_name, by_id = {}, {}
    classes, exports = {}, {}
    for item in modules:
        classes.update(item["classes"])
        exports.update(item["exports"])
    for item in functions:
        by_name.setdefault(item["name"],[]).append(item)
        by_id.setdefault(item["id"],[]).append(item)
        classes.update(item.get("_classes",{}))
        exports.update(item.get("_exports",{}))
    unique = {key:items[0] for key,items in by_id.items() if len(items)==1}
    return {"by_id":unique,"by_qualified":unique,"by_name":by_name,
            "classes":classes,"exports":exports,"mro":{}}


def _expand(target, exports):
    visited = set()
    while target and target not in visited:
        visited.add(target)
        parts = target.split(".")
        for size in range(len(parts),0,-1):
            if replacement := exports.get(".".join(parts[:size])):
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


def resolve_call(site, registry):
    target = _expand(site.get("target"),registry["exports"])
    if not target:
        return None,None
    if receiver := _expand(site.get("receiver"),registry["exports"]):
        return _method(receiver,target.rsplit(".",1)[-1],registry,super_call=site["super_call"])
    if target in registry["classes"]:
        return _method(target,"__init__",registry)
    if direct := registry["by_id"].get(target):
        return direct,"qualified"
    parent,_,member = target.rpartition(".")
    if parent in registry["classes"]:
        return _method(parent,member,registry)
    return None,None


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
                edges.append({
                    "from":caller["id"],"from_file":caller["file"],"to":callee["id"],"to_file":callee["file"],
                    "call":site["expression"],"confidence":confidence,
                    **{name:site[name] for name in ("line","column","keywords","positional_count","starred",
                                                   "result_keys","usage","awaited")},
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
        for key in ("source", "call_sites", "_classes", "_exports"):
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
