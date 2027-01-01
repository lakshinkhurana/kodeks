"""Bounded, source-level evidence for changed Python definitions and call sites."""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass, field
import re

from arch.graph import analyze_source
from core.diff_parser import changed_files_for_context


@dataclass
class ChangeSet:
    definitions: set[str] = field(default_factory=set)
    head_definitions: set[str] = field(default_factory=set)
    stale_alias_prefixes: set[str] = field(default_factory=set)
    upstream: dict[str, tuple[str, frozenset[str]]] = field(default_factory=dict)
    exception_contracts: set[str] = field(default_factory=set)
    downstream: list[tuple[tuple[str,...],str,str,bool]] = field(default_factory=list)
    touched: dict[str, set[int]] = field(default_factory=dict)
    parsed_paths: set[str] = field(default_factory=set)


def diff_lines(diff: str) -> dict[str, set[int]]:
    """Old-side lines, with an insertion anchor when no old line was removed."""
    touched: dict[str,set[int]] = {}
    for section in re.split(r"(?=^diff --git )",diff,flags=re.MULTILINE):
        paths=changed_files_for_context(section)
        if not paths:
            continue
        path=paths[0]
        lines=touched.setdefault(path,set())
        old=None
        for line in section.splitlines():
            if match:=re.match(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@",line):
                old=int(match[1])
            elif old is not None and line.startswith("-"):
                lines.add(old)
                old+=1
            elif old is not None and line.startswith("+"):
                lines.add(max(1,old-1))
            elif old is not None and line.startswith(" "):
                old+=1
    return touched


def _nodes(node):
    for child in ast.iter_child_nodes(node):
        if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):
            continue
        yield child
        yield from _nodes(child)


def _dump(node):
    return ast.dump(node,include_attributes=False) if node is not None else ""


def _signature(node):
    args=node.args
    groups=tuple(tuple(a.arg for a in group) for group in (args.posonlyargs,args.args,args.kwonlyargs))
    return (groups,args.vararg.arg if args.vararg else None,args.kwarg.arg if args.kwarg else None,
            tuple(map(_dump,args.defaults)),tuple(map(_dump,args.kw_defaults)),isinstance(node,ast.AsyncFunctionDef))


def _keywords(node):
    return {a.arg for a in (*node.args.args,*node.args.kwonlyargs)}


def _renamed_keywords(left,right,old,new):
    if tuple(map(len,old[0]))!=tuple(map(len,new[0])) or old[1:]!=new[1:]:
        return frozenset()
    retained=_keywords(left)&_keywords(right)
    moved={name for before,after in zip(old[0],new[0]) for a,b in zip(before,after)
           if a!=b for name in (a,b)}
    return frozenset() if retained&moved else frozenset(_keywords(left)-_keywords(right))


def _return_values(nodes):
    return [node.value for node in nodes if isinstance(node,ast.Return)]


def _keys(value):
    if not isinstance(value,ast.Dict) or not all(
        isinstance(k,ast.Constant) and isinstance(k.value,str) for k in value.keys
    ):
        return None
    return {key.value:_dump(item) for key,item in zip(value.keys,value.values)}


def _definitions(nodes):
    definitions={}
    for node in nodes:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name):
                    definitions.setdefault(target.id,[]).append(node.value)
        elif isinstance(node,(ast.AnnAssign,ast.AugAssign)) and isinstance(node.target,ast.Name):
            definitions.setdefault(node.target.id,[]).append(node)
    return definitions


def _dependencies(values,nodes):
    definitions=_definitions(nodes)
    queue=list(values)
    seen=set()
    reached=[]
    while queue:
        value=queue.pop()
        if value is None:
            continue
        reached.append(value)
        for child in ast.walk(value):
            if isinstance(child,ast.Name) and isinstance(child.ctx,ast.Load) and child.id not in seen:
                seen.add(child.id)
                queue.extend(definitions.get(child.id,()))
    return reached


def _return_change(before,after,left,right):
    old=_return_values(left)
    new=_return_values(right)
    if _dump(before.returns)!=_dump(after.returns):
        return "return_contract",frozenset()
    if len(old)==len(new)==1 and (old_dict:=_keys(old[0])) is not None and (new_dict:=_keys(new[0])) is not None:
        affected=frozenset(k for k,value in old_dict.items() if new_dict.get(k)!=value)
        if affected:
            return "return_keys",affected
        if not set(new_dict)<=set(old_dict):
            return None
    if list(map(_dump,_dependencies(old,left)))!=list(map(_dump,_dependencies(new,right))):
        return "returned_value",frozenset()
    return None


def _raise_signatures(nodes):
    return Counter(_dump(node) for node in nodes if isinstance(node,ast.Raise))


def _exception_change(before,after):
    if _raise_signatures(before)!=_raise_signatures(after):
        return "exception_contract",frozenset()
    return None


def _predicate_sites(before,after,nodes,sites):
    old=[node.test for node in before if isinstance(node,(ast.If,ast.While,ast.IfExp,ast.Assert))]
    new=[node.test for node in after if isinstance(node,(ast.If,ast.While,ast.IfExp,ast.Assert))]
    changed=_different(old,new,key=_dump)
    calls=[call for node in _dependencies(changed,nodes) for call in ast.walk(node) if isinstance(call,ast.Call)]
    locations={(call.lineno,call.col_offset) for call in calls}
    return [site for site in sites if (site["line"],site["column"]) in locations]


def _site_key(site):
    return site["fingerprint"],tuple(site["candidates"])


def _different(before,after,*,key):
    existing=Counter(map(key,before))
    result=[]
    for item in after:
        identity=key(item)
        if existing[identity]:
            existing[identity]-=1
        else:
            result.append(item)
    return result


def _append_calls(result,sites,reason,seed,classes):
    for site in sites:
        receiver=site.get("receiver")
        candidates=[] if site.get("super_call") else list(site["candidates"])
        if receiver in classes and site.get("target"):
            member=site["target"].rsplit(".",1)[-1]
            seen={receiver}
            bases=classes[receiver]
            # Only the known linear case is safe without the full revision registry.
            while len(bases)==1 and bases[0] and bases[0] not in seen and len(seen)<8:
                parent=bases[0]
                seen.add(parent)
                candidates.append(f"{parent}.{member}")
                bases=classes.get(parent,[])
        if candidates:
            result.downstream.append((tuple(dict.fromkeys(candidates)),reason,seed,bool(receiver)))


def analyze_changes(diff: str, sources: dict[str,tuple[str | None,str | None]]) -> ChangeSet:
    changes=ChangeSet(touched=diff_lines(diff))
    for path,(old,new) in sorted(sources.items()):
        if not path.endswith(".py"):
            continue
        try:
            before=analyze_source(old or "",path)
            after=analyze_source(new or "",path)
        except (SyntaxError,ValueError,RecursionError):
            continue
        changes.parsed_paths.add(path)
        original=before["definitions"]
        revised=after["definitions"]
        old_sites={f["id"]:f["call_sites"] for f in before["functions"]}
        new_sites={f["id"]:f["call_sites"] for f in after["functions"]}
        old_classes,new_classes=before["classes"],after["classes"]
        changes.head_definitions.update(revised)
        for old_map,new_map in ((old_classes,new_classes),(before["exports"],after["exports"])):
            changes.stale_alias_prefixes.update(key for key in old_map.keys() | new_map.keys()
                                                if old_map.get(key)!=new_map.get(key))
        changed_classes={identity for identity in set(old_classes)&set(new_classes)
                         if old_classes[identity]!=new_classes[identity]}
        for identity in sorted(set(original)|set(revised)):
            left,right=original.get(identity),revised.get(identity)
            old_calls,new_calls=old_sites.get(identity,[]),new_sites.get(identity,[])
            removed=_different(new_calls,old_calls,key=_site_key)
            added=_different(old_calls,new_calls,key=_site_key)
            if identity.rpartition(".")[0] in changed_classes:
                changes.upstream[identity]=("inheritance",frozenset())
                _append_calls(changes,[site for site in old_calls if site.get("super_call")],
                              "removed_or_modified_call",identity,old_classes)
                _append_calls(changes,[site for site in new_calls if site.get("super_call")],
                              "added_or_modified_call",identity,new_classes)
            if _dump(left)==_dump(right) and not (removed or added):
                continue
            changes.definitions.add(identity)
            if left is not None and right is None:
                changes.upstream[identity]=("removed_definition",frozenset())
            elif left is not None and right is not None:
                before_nodes,after_nodes=list(_nodes(left)),list(_nodes(right))
                old_signature,new_signature=_signature(left),_signature(right)
                if _exception_change(before_nodes,after_nodes):
                    changes.exception_contracts.add(identity)
                if old_signature!=new_signature:
                    changes.upstream[identity]=("signature",_renamed_keywords(left,right,old_signature,new_signature))
                elif impact:=_return_change(left,right,before_nodes,after_nodes):
                    changes.upstream[identity]=impact
                elif identity in changes.exception_contracts:
                    changes.upstream[identity]=("exception_contract",frozenset())
                _append_calls(changes,_predicate_sites(before_nodes,after_nodes,after_nodes,new_calls),
                              "changed_guard",identity,new_classes)
            _append_calls(changes,removed,"removed_or_modified_call",identity,old_classes)
            _append_calls(changes,added,"added_or_modified_call",identity,new_classes)
        for reason,left,right in (
            ("added_or_modified_call",before,after),
            ("removed_or_modified_call",after,before),
        ):
            _append_calls(changes,_different(left["module_calls"],right["module_calls"],key=_site_key),
                          reason,path,right["classes"])
    return changes
