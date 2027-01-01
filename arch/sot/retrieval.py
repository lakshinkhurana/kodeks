"""Revision-pinned, bounded retrieval using qualified call and contract evidence."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import PurePosixPath

from arch.sot.changes import analyze_changes


_EXCERPT_MARKER = "=== REFERENCED BASE CODE (UNTRUSTED EVIDENCE) ==="
_EXCERPT_FOOTER = "================================================="
_MAX_EXCERPT_FILES = 2
_MAX_EXCERPTS = 2
_MAX_FULL_BODY_LINES = 20
_EXCERPT_WINDOW_BEFORE = 3
_EXCERPT_WINDOW_AFTER = 8
_EXCERPT_REASONS = frozenset({
    "exception_contract",
    "signature",
    "removed_keyword",
    "removed_definition",
    "return_contract",
    "return_keys",
    "returned_value",
    "propagated_return",
    "forwarded_contract",
    "inheritance",
    "removed_or_modified_call",
})


@dataclass(frozen=True)
class RetrievalLimits:
    depth: int = 2
    visited: int = 48
    symbols: int = 8
    tokens: int = 2400
    per_seed: int = 4
    excerpt_bytes: int = 1600

    @classmethod
    def configured(cls):
        settings={}
        for field,maximum in (
            ("depth",4),("visited",256),("symbols",32),("tokens",8000),("per_seed",20),("excerpt_bytes",4000)
        ):
            if value:=os.getenv(f"SOT_MAX_{field.upper()}"):
                try:
                    settings[field]=min(maximum,max(0,int(value)))
                except ValueError:
                    continue
        return cls(**settings)


@dataclass(frozen=True)
class ContextItem:
    symbol_id: str
    reason: str
    depth: int
    seed: str
    rank: int
    call_line: int | None = None


@dataclass(frozen=True)
class RetrievalResult:
    text: str = ""
    items: tuple[ContextItem,...] = ()
    visited: int = 0


_REASON={
    "added_or_modified_call": "target of an added or changed call",
    "removed_or_modified_call": "target of a removed or changed call",
    "changed_guard": "provides an input to a changed condition",
    "removed_definition": "calls the removed definition",
    "signature": "calls the changed signature",
    "removed_keyword": "passes a keyword removed by the changed signature",
    "return_contract": "uses a changed return contract",
    "inheritance": "calls a method with a changed base class",
    "return_keys": "uses a changed return mapping",
    "returned_value": "consumes a changed return value",
    "propagated_return": "consumes an affected caller's return value",
    "forwarded_contract": "supplies a return value forwarded by the changed callee",
    "exception_contract": "calls a definition whose exception contract changed",
    "diff_lines": "calls a definition touched by the diff",
}


def _priority(item):
    return (-item.rank,item.depth,item.symbol_id,item.seed,item.reason)


def _call_effect(edge,kind,keys):
    site=edge.call_site
    usage=site.get("usage")
    if kind=="signature" and keys:
        if keys.intersection(site.get("keywords",())):
            return "removed_keyword",120
        # A call with only unchanged keywords or positional arguments still binds.
        if "keywords" in site and not site.get("starred"):
            return None
    if kind=="return_keys":
        used=site.get("result_keys",())
        if used and not keys.intersection(used):
            return None
        if used:
            return kind,110
    if kind=="exception_contract":
        return kind,115 if usage=="effect" else 90
    if kind in {"return_contract","return_keys","returned_value","propagated_return"} and usage=="effect":
        return None
    return kind,95 if usage=="return" else 80


def _line(symbol,item):
    path=PurePosixPath(symbol.rel_file)
    label=str(path) if not path.is_absolute() and ".." not in path.parts else ""
    params=", ".join(symbol.parameters)
    annotation=f" -> {symbol.return_type}" if symbol.return_type else ""
    signature=f"{'async ' if symbol.is_async else ''}{symbol.id}({params}){annotation}"
    location=f" ({label}:{symbol.start_line})" if label else ""
    return f"- {signature[:240]}{location[:160]}: {_REASON[item.reason]}; trigger: {item.seed[:140]}."


def _ranked_prompt(candidates,symbols,limits,changed_paths):
    prefix="=== REPOSITORY ARCHITECTURAL CONTEXT ===\n"
    suffix="=========================================\n"
    remaining=limits.tokens-len((prefix+suffix).encode())
    if remaining<=0:
        return "",()
    items=[]
    selected=[]
    used={}
    def order(item):
        symbol=symbols.get(item.symbol_id)
        # Reserve context for outside callers when a returned value crosses boundaries.
        local=(symbol is not None and symbol.rel_file in changed_paths and item.reason=="returned_value")
        return (_priority(item)[0]+(22 if local else 0),*_priority(item)[1:])

    for item in sorted(candidates.values(),key=order):
        if len(items)>=limits.symbols:
            break
        if item.symbol_id not in symbols or used.get(item.seed,0)>=limits.per_seed:
            continue
        line=_line(symbols[item.symbol_id],item)+"\n"
        cost=len(line.encode())
        if cost>remaining:
            continue
        remaining-=cost
        used[item.seed]=used.get(item.seed,0)+1
        selected.append(line)
        items.append(item)
    return (prefix+"".join(selected)+suffix,tuple(items)) if items else ("",())


def _safe_rel_py(path):
    if not isinstance(path,str) or not path.endswith(".py"):
        return False
    parsed=PurePosixPath(path)
    return not parsed.is_absolute() and "\\" not in path and all(part not in {"",".",".."} for part in path.split("/"))


def _clip_excerpt_block(header,numbered,win_start,anchor_line,budget):
    if anchor_line is None or not (win_start<=anchor_line<win_start+len(numbered)):
        return None
    marker="   # ... (clipped)\n"
    start=anchor_line-win_start
    prefix=marker if start>0 else ""
    chosen=[]
    for idx in range(start,len(numbered)):
        more=marker if idx+1<len(numbered) else ""
        candidate=header+prefix+"".join(chosen+[numbered[idx]])+more
        if len(candidate.encode())>budget:
            break
        chosen.append(numbered[idx])
    if not chosen:
        return None
    suffix=marker if start+len(chosen)<len(numbered) else ""
    return header+prefix+"".join(chosen)+suffix


def _expand_source_excerpts(items,facts,limits,commit_sha,changed_files,changes,sources,source_loader):
    if source_loader is None or limits.excerpt_bytes<=0 or not items:
        return ""
    excluded=set(changed_files)|set(changes.touched)
    if sources:
        excluded.update(
            path for path,pair in sources.items()
            if not isinstance(pair,tuple) or len(pair)!=2 or pair[0] is None or pair[0]!=pair[1]
        )
    selected_files=[]
    selected_items=[]
    seen_files=set()
    for item in items:
        if item.reason not in _EXCERPT_REASONS:
            continue
        symbol=facts.get(item.symbol_id)
        if symbol is None or not _safe_rel_py(symbol.rel_file) or symbol.rel_file in excluded:
            continue
        if not (isinstance(symbol.start_line,int) and isinstance(symbol.end_line,int)
                and 1<=symbol.start_line<=symbol.end_line):
            continue
        if symbol.rel_file not in seen_files:
            if len(seen_files)>=_MAX_EXCERPT_FILES:
                continue
            seen_files.add(symbol.rel_file)
            selected_files.append(symbol.rel_file)
        selected_items.append((item,symbol))
        if len(selected_items)>=_MAX_EXCERPTS:
            break
    if not selected_files:
        return ""
    file_texts={}
    if sources:
        for path in selected_files:
            pair=sources.get(path)
            if isinstance(pair,tuple) and len(pair)==2 and isinstance(pair[0],str) and pair[0]==pair[1]:
                file_texts[path]=pair[0]
    missing_paths=[path for path in selected_files if path not in file_texts]
    if missing_paths:
        try:
            loaded=source_loader(missing_paths) or {}
        except Exception:
            loaded={}
        for path in missing_paths:
            content=loaded.get(path)
            if isinstance(content,str):
                file_texts[path]=content
    remaining=limits.excerpt_bytes-len(f"{_EXCERPT_MARKER}\n{_EXCERPT_FOOTER}\n".encode())
    if remaining<=0 or not file_texts:
        return ""
    blocks=[]
    seen_ranges=set()
    short_sha=commit_sha[:7]
    for item,symbol in selected_items:
        content=file_texts.get(symbol.rel_file)
        if not content:
            continue
        lines=content.splitlines()
        if symbol.start_line>len(lines):
            continue
        fn_end=min(symbol.end_line,len(lines))
        if fn_end-symbol.start_line+1<=_MAX_FULL_BODY_LINES:
            win_start,win_end=symbol.start_line,fn_end
        elif item.call_line is not None and symbol.start_line<=item.call_line<=fn_end:
            win_start=max(symbol.start_line,item.call_line-_EXCERPT_WINDOW_BEFORE)
            win_end=min(fn_end,item.call_line+_EXCERPT_WINDOW_AFTER)
        else:
            win_start=symbol.start_line
            win_end=min(fn_end,symbol.start_line+_MAX_FULL_BODY_LINES-1)
        key=(symbol.rel_file,win_start,win_end)
        if key in seen_ranges:
            continue
        anchor_line=item.call_line if item.call_line is not None else symbol.start_line
        if not (win_start<=anchor_line<=win_end):
            continue
        seen_ranges.add(key)
        header=f"--- {symbol.rel_file}:{win_start}-{win_end} ({symbol.id}, unchanged base @ {short_sha}) ---\n"
        numbered=[f"{ln:>4}: {lines[ln-1]}\n" for ln in range(win_start,win_end+1)]
        block=header+"".join(numbered)
        if len(block.encode())>remaining:
            block=_clip_excerpt_block(header,numbered,win_start,anchor_line,remaining)
            if block is None:
                continue
        remaining-=len(block.encode())
        blocks.append(block)
    if not blocks:
        return ""
    return f"{_EXCERPT_MARKER}\n"+"".join(blocks)+f"{_EXCERPT_FOOTER}\n"


def retrieve_context(
    repository, changed_files, store, commit_sha, *, diff="", sources=None, limits=None, repo_id=None, snapshot=None,
    source_loader=None,
):
    """Rank only routed evidence. Byte budget conservatively caps prompt tokens."""
    limits=limits or RetrievalLimits.configured()
    if not changed_files or not min(limits.depth,limits.visited,limits.symbols,limits.tokens,limits.per_seed):
        return RetrievalResult()
    changes=analyze_changes(diff,sources or {})
    missing=[path for path in changed_files if path in changes.touched and path not in changes.parsed_paths]
    if not changes.upstream and not changes.downstream and not missing:
        return RetrievalResult()
    snapshot=snapshot or store.get_snapshot(repository,commit_sha,repo_id=repo_id)
    if (snapshot is None or snapshot.commit_sha!=commit_sha or snapshot.repository!=repository
            or (repo_id is not None and snapshot.repo_id!=repo_id)):
        return RetrievalResult()
    if missing:
        for symbol in store.get_symbols(repository,files=missing,snapshot=snapshot):
            if any(symbol.start_line<=line<=symbol.end_line for line in changes.touched[symbol.rel_file]):
                changes.upstream.setdefault(symbol.id,("diff_lines",frozenset()))
                changes.definitions.add(symbol.id)

    candidates={}
    traversed=set()
    visited=set()
    changed=changes.definitions

    def visit(symbol_id):
        if symbol_id in visited:
            return True
        if len(visited)>=limits.visited:
            return False
        visited.add(symbol_id)
        return True

    def offer(symbol_id,reason,depth,seed,rank,call_line=None):
        if symbol_id in changed or symbol_id==seed:
            return False
        if not visit(symbol_id):
            return False
        line=call_line if isinstance(call_line,int) and not isinstance(call_line,bool) and call_line>0 else None
        item=ContextItem(symbol_id,reason,depth,seed,rank,line)
        if symbol_id not in candidates or _priority(item)<_priority(candidates[symbol_id]):
            candidates[symbol_id]=item
        return True

    groups=sorted(set(changes.downstream),key=lambda x:(x[1]=="changed_guard",x))
    lookup=list(dict.fromkeys(target for targets,_,_,_ in groups for target in targets))[:limits.visited]
    resolved=store.resolve_symbol_ids(repository,lookup,snapshot=snapshot) if lookup else {}
    facts={fact.id:fact for fact in resolved.values()}
    # Keep room for at least one upstream seed and caller when both directions
    # have work. A single visit can still produce one downstream result.
    downstream_cap=limits.visited
    if changes.upstream and groups and limits.visited >= 2:
        downstream_cap=min(limits.visited//2, max(0, limits.visited-2))

    def offer_downstream(cap):
        for targets,reason,seed,method in groups:
            for target in targets:
                fact=resolved.get(target)
                # Head definitions, changed ancestry and changed exports override
                # inherited/re-export aliases from the base snapshot.
                if reason!="removed_or_modified_call" and (not fact or fact.id!=target):
                    if target in changes.head_definitions or any(
                        target==prefix or target.startswith(prefix+".")
                        for prefix in changes.stale_alias_prefixes
                    ):
                        break
                if fact and (not method or fact.class_name):
                    if fact.id in visited or len(visited)<cap:
                        offer(fact.id,reason,1,seed,104 if reason!="changed_guard" else 88)
                    break

    offer_downstream(downstream_cap)

    frontier=[(identity,identity,kind,keys) for identity,(kind,keys) in sorted(changes.upstream.items())][:limits.visited]
    for depth in range(1,limits.depth+1):
        if not frontier:
            break
        by_target={}
        for target,seed,kind,keys in frontier:
            # Do not fill the last available visit with another seed when
            # a seed is already queued; its callers need that visit.
            if by_target and target not in visited and len(visited)>=limits.visited-1:
                break
            if (target,seed) not in traversed and len(traversed)<limits.visited and visit(target):
                traversed.add((target,seed))
                by_target.setdefault(target,[]).append((seed,kind,keys))
        if not by_target:
            break
        next_frontier=[]
        edges=store.get_neighbors(snapshot,list(by_target),incoming=True,limit=limits.visited*4)
        for edge in edges:
            for seed,kind,keys in by_target.get(edge.to_symbol,()):
                effect=_call_effect(edge,kind,keys)
                exc_direct=(depth==1 and edge.to_symbol in changes.exception_contracts)
                if effect is None and not exc_direct:
                    continue
                if effect is not None:
                    reason,rank=effect
                else:
                    reason,rank=("exception_contract",115 if edge.call_site.get("usage")=="effect" else 90)
                caller=edge.from_symbol
                accepted=offer(caller,reason,depth,seed,rank-18*(depth-1),call_line=edge.call_site.get("line"))
                if (accepted or caller in changed) and kind in {
                    "return_contract","return_keys","returned_value","propagated_return"
                } and edge.call_site.get("usage")=="return":
                    # Whole-value forwarding preserves a contract; computations
                    # only establish that the caller's returned value may change.
                    if kind in {"return_contract","return_keys"} and edge.call_site.get("delivery")=="forwarded":
                        next_frontier.append((caller,seed,kind,keys))
                    else:
                        next_frontier.append((caller,seed,"propagated_return",frozenset()))
        frontier=sorted(set(next_frontier))[:limits.visited]

    offer_downstream(limits.visited)

    # Follow calls that forward another function's return, rather than all descendant edges.
    frontier={item.symbol_id:item for item in candidates.values() if item.reason=="added_or_modified_call"}
    for depth in range(2,limits.depth+1):
        if not frontier:
            break
        descendants={}
        for edge in store.get_neighbors(snapshot,sorted(frontier),incoming=False,limit=limits.visited*2):
            parent=frontier.get(edge.from_symbol)
            if not parent or edge.call_site.get("delivery")!="forwarded" or (edge.to_symbol,parent.seed) in traversed:
                continue
            if len(traversed)>=limits.visited or not visit(edge.to_symbol):
                break
            traversed.add((edge.to_symbol,parent.seed))
            if offer(edge.to_symbol,"forwarded_contract",depth,parent.seed,64-10*(depth-2)):
                descendants[edge.to_symbol]=candidates[edge.to_symbol]
        frontier=descendants

    if not candidates:
        return RetrievalResult(visited=len(visited))
    remaining=sorted(candidates.keys()-facts.keys())
    if remaining:
        facts.update({item.id:item for item in store.get_symbols(repository,symbol_ids=remaining,snapshot=snapshot)})
    text,items=_ranked_prompt(candidates,facts,limits,changed_files)
    if text:
        excerpts=_expand_source_excerpts(items,facts,limits,commit_sha,changed_files,changes,sources,source_loader)
        if excerpts:
            text=f"{text}\n{excerpts}"
    return RetrievalResult(text,items,len(visited))
