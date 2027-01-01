import difflib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
import mongomock

from arch.sot import SourceOfTruthStore, index_repository
from arch.sot.changes import StateChange, analyze_changes
from arch.sot.retrieval import ContextItem, RetrievalLimits, retrieve_context
from core.github_api import _matches_diff, fetch_review_sources


def file_diff(path,old,new):
    return f"diff --git a/{path} b/{path}\n"+"".join(difflib.unified_diff(
        old.splitlines(keepends=True),new.splitlines(keepends=True),
        fromfile=f"a/{path}",tofile=f"b/{path}"))


class RetrievalTests(unittest.TestCase):
    repo="owner/repo"

    def index(self,files,revision="base"):
        self.store=getattr(self,"store",SourceOfTruthStore(db=mongomock.MongoClient().test))
        with TemporaryDirectory() as root:
            for name,content in files.items():
                path=Path(root)/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(content)
            index_repository(root,self.repo,revision,self.store,repo_id=19)

    def retrieve(self,path,old,new,**kwargs):
        return retrieve_context(self.repo,[path],self.store,"base",diff=file_diff(path,old,new),
                                sources={path:(old,new)},**kwargs)

    def ids(self,result):
        return [item.symbol_id for item in result.items]

    def test_keyword_rename_uses_explicit_caller_evidence(self):
        old="def take(count):\n    return count\n"
        new="def take(size):\n    return size\n"
        self.index({"service.py":old,"client.py":
                    "from service import take as send\n"
                    "def keyword():\n    return send(count=2)\n"
                    "def positional():\n    return send(2)\n"})
        result=self.retrieve("service.py",old,new)
        self.assertEqual(self.ids(result),["client.keyword"])
        self.assertEqual(result.items[0].reason,"removed_keyword")

    def test_compound_signature_edit_keeps_positional_callers(self):
        old="def take(count, retry=1):\n    return count\n"
        new="def take(count, attempts, deadline):\n    return count\n"
        self.index({"service.py":old,"client.py":
                    "from service import take\ndef start():\n    return take(2)\n"})
        self.assertEqual(self.ids(self.retrieve("service.py",old,new)),["client.start"])

    def test_contract_change_and_additive_keys(self):
        old="def values():\n    return {'total': 1, 'count': 2}\n"
        new="def values():\n    return {'sum': 1, 'count': 2}\n"
        self.index({"service.py":old,"client.py":
                    "from service import values\n"
                    "def total():\n    return values()['total']\n"
                    "def count():\n    return values()['count']\n"})
        self.assertEqual(self.ids(self.retrieve("service.py",old,new)),["client.total"])
        additive="def values():\n    return {'total': 1, 'count': 2, 'data': 3}\n"
        self.assertEqual(self.retrieve("service.py",old,additive).text,"")

    def test_multiline_modified_args_and_removed_release(self):
        old=("from stock import release as back\nfrom totals import calculate\n"
             "def finish():\n    back(1)\n    return calculate(\n        amount=2,\n    )\n")
        new=old.replace("    back(1)\n","").replace("amount=2","amount=3")
        self.index({"checkout.py":old,"stock.py":"def release(quantity):\n    return None\n",
                    "totals.py":"def calculate(amount):\n    return amount\n",
                    "unrelated.py":"def calculate(amount):\n    return 5\n"})
        result=self.retrieve("checkout.py",old,new)
        self.assertEqual(set(self.ids(result)),{"stock.release","totals.calculate"})
        self.assertEqual(len(result.items),2)

    def test_multihop_cycle_deterministic_and_bounded(self):
        old="def values():\n    return 2\n"
        new=old.replace("2","3")
        self.index({"service.py":old,"proxy.py":
                    "from service import values\n"
                    "def bridge():\n    return values()\n"
                    "def outer():\n    return bridge()\n"
                    "def cycle():\n    return cycle() or bridge()\n"})
        first=self.retrieve("service.py",old,new)
        self.assertEqual(first,self.retrieve("service.py",old,new))
        self.assertEqual({item.symbol_id:item.depth for item in first.items},
                         {"proxy.bridge":1,"proxy.outer":2,"proxy.cycle":2})
        limit=RetrievalLimits(depth=1,symbols=1,visited=3,tokens=500,per_seed=1)
        bounded=self.retrieve("service.py",old,new,limits=limit)
        self.assertEqual(self.ids(bounded),["proxy.bridge"])
        self.assertLessEqual(bounded.visited,3)
        self.assertLessEqual(len(bounded.text.encode()),500)
        self.assertFalse(self.retrieve("service.py",old,new,limits=RetrievalLimits(tokens=20)).text)

    def test_alias_resolution_is_exact_unique_and_revision_scoped(self):
        from arch.sot.changes import ChangeSet
        self.index({"service.py": "def run():\n    return 1\ndef other():\n    return 2\n"})
        snapshot=self.store.get_snapshot(self.repo,"base",repo_id=19)
        collection=self.store.db.sot_symbols
        collection.update_one({"snapshot_id":snapshot.generation,"id":"service.run"},
                              {"$set":{"aliases":["public.run","shared.run"]}})
        collection.update_one({"snapshot_id":snapshot.generation,"id":"service.other"},
                              {"$set":{"aliases":["shared.run"]}})
        found=self.store.resolve_symbol_ids(self.repo,["public.run","shared.run","service.run","run"],snapshot=snapshot)
        self.assertEqual({key:fact.id for key,fact in found.items()},
                         {"public.run":"service.run","service.run":"service.run"})
        changes=ChangeSet(downstream=[(("public.run",),"added_or_modified_call","client.call",False)])
        with patch("arch.sot.retrieval.analyze_changes",return_value=changes):
            result=retrieve_context(self.repo,["client.py"],self.store,"base",repo_id=19)
        self.assertEqual(self.ids(result),["service.run"])
        self.index({"service.py":"def run():\n    return 3\n"},revision="next")
        next_snapshot=self.store.get_snapshot(self.repo,"next",repo_id=19)
        self.assertEqual(self.store.resolve_symbol_ids(self.repo,["public.run"],snapshot=next_snapshot),{})

    def test_downstream_budget_reserves_upstream_with_cycle(self):
        from arch.sot.changes import ChangeSet
        self.index({"service.py":"def changed(x):\n    return x\ndef a():\n    return 1\ndef b():\n    return 2\ndef c():\n    return 3\n",
                    "client.py":"from service import changed\ndef caller():\n    return changed(1) or caller()\n"})
        changes=ChangeSet(definitions={"service.changed"},
            upstream={"service.changed":("signature",frozenset())},
            downstream=[((f"service.{name}",),"added_or_modified_call","service.changed",False)
                        for name in ("a","b","c")])
        limits=RetrievalLimits(depth=2,visited=3,symbols=8,tokens=2400,per_seed=4)
        with patch("arch.sot.retrieval.analyze_changes",return_value=changes):
            first=retrieve_context(self.repo,["service.py"],self.store,"base",limits=limits)
            again=retrieve_context(self.repo,["service.py"],self.store,"base",limits=limits)
        self.assertEqual(first,again)
        self.assertIn("client.caller",self.ids(first))
        self.assertIn("service.a",self.ids(first))
        self.assertLessEqual(first.visited,3)
        with patch("arch.sot.retrieval.analyze_changes",return_value=changes):
            tiny=retrieve_context(self.repo,["service.py"],self.store,"base",
                                  limits=RetrievalLimits(visited=2))
            single=retrieve_context(self.repo,["service.py"],self.store,"base",
                                    limits=RetrievalLimits(visited=1))
        self.assertEqual(self.ids(tiny),["client.caller"])
        self.assertLessEqual(tiny.visited,2)
        self.assertLessEqual(single.visited,1)

    def test_downstream_contract_requires_whole_forwarding(self):
        old="def start():\n    return 0\n"
        new="from service import direct, derived\ndef start():\n    return direct() + derived()\n"
        self.index({"client.py":old,"service.py":
                    "def leaf():\n    return 1\n"
                    "def direct():\n    return leaf()\n"
                    "def derived():\n    return leaf() + 1\n"})
        result=self.retrieve("client.py",old,new)
        items={item.symbol_id:item for item in result.items}
        self.assertEqual(set(items),{"service.direct","service.derived","service.leaf"})
        self.assertEqual(items["service.leaf"].seed,"client.start")
        # The derived function alone cannot claim a forwarded contract.
        new_derived="from service import derived\ndef start():\n    return derived()\n"
        self.assertEqual(set(self.ids(self.retrieve("client.py",old,new_derived))),{"service.derived"})

    def test_upstream_contract_forwarding_and_derived_values(self):
        old="def source() -> int:\n    return 1\n"
        new=old.replace("int","str")
        self.index({"service.py":old,"proxy.py":
                    "from service import source\n"
                    "def direct():\n    return source()\n"
                    "def derived():\n    return source() + 1\n"
                    "def outer_direct():\n    return direct()\n"
                    "def outer_derived():\n    return derived()\n"})
        items={item.symbol_id:item for item in self.retrieve("service.py",old,new).items}
        self.assertEqual(items["proxy.outer_direct"].reason,"return_contract")
        self.assertEqual(items["proxy.outer_derived"].reason,"propagated_return")

    def test_head_override_blocks_base_inherited_alias_for_added_calls(self):
        old=("class Base:\n    def work(self):\n        return 1\n"
             "class Sub(Base):\n    pass\n"
             "def call():\n    return 0\n")
        new=old.replace("    pass\n","    def work(self):\n        return 2\n").replace("return 0","return Sub().work()")
        self.index({"service.py":old})
        self.assertNotIn("service.Base.work",self.ids(self.retrieve("service.py",old,new)))
        old_call=old.replace("return 0","return Sub().work()")
        self.index({"service.py":old_call})
        removed=old_call.replace("return Sub().work()","return 0")
        self.assertIn("service.Base.work",self.ids(self.retrieve("service.py",old_call,removed)))

    def test_changed_ancestry_blocks_stale_inherited_alias(self):
        old=("class Base:\n    def work(self):\n        return 1\n"
             "class Other:\n    def work(self):\n        return 2\n"
             "class Sub(Base):\n    pass\n"
             "def call():\n    return 0\n")
        new=old.replace("Sub(Base)","Sub(Other)").replace("return 0","return Sub().work()")
        self.index({"service.py":old})
        self.assertNotIn("service.Base.work",self.ids(self.retrieve("service.py",old,new)))

    def test_changed_export_blocks_stale_alias_for_new_call(self):
        old_api="from first import work as run\n"
        new_api="from second import work as run\n"
        old_client="def call():\n    return 0\n"
        new_client="from api import run\ndef call():\n    return run()\n"
        self.index({"api.py":old_api,"client.py":old_client,
                    "first.py":"def work():\n    return 1\n",
                    "second.py":"def work():\n    return 2\n"})
        result=retrieve_context(self.repo,["api.py","client.py"],self.store,"base",
            sources={"api.py":(old_api,new_api),"client.py":(old_client,new_client)},
            diff=file_diff("api.py",old_api,new_api)+file_diff("client.py",old_client,new_client))
        self.assertNotIn("first.work",self.ids(result))

    def test_revision_pin_and_repository_identity(self):
        old="def values():\n    return 2\n"
        new=old.replace("2","3")
        self.index({"service.py":old,"client.py":
                    "from service import values\ndef take():\n    return values()\n"})
        self.index({"service.py":new},revision="next")
        self.assertEqual(self.ids(self.retrieve("service.py",old,new,repo_id=19)),["client.take"])
        self.assertFalse(self.retrieve("service.py",old,new,repo_id=20).text)

    def test_docstring_change_and_unbound_calls_do_not_broaden(self):
        old='def values():\n    """Before."""\n    return helper()\n'
        new=old.replace("Before","After").replace("helper()","unbound()")
        self.index({"service.py":old,"unrelated.py":"def unbound():\n    return 0\n"})
        self.assertFalse(self.retrieve("service.py",old,old.replace("Before","After")).text)
        self.assertFalse(self.retrieve("service.py",old,new).text)


class SourceTests(unittest.TestCase):
    def test_contents_uses_both_commit_refs_then_verifies_patch(self):
        old="def item():\n    return 2\n"
        new=old.replace("2","3")
        requests=[]
        def respond(request):
            requests.append(request)
            value=old if request.url.params["ref"]=="a"*40 else new
            return httpx.Response(200,text=value)
        with patch("core.github_api.httpx.Client",return_value=httpx.Client(transport=httpx.MockTransport(respond))):
            result=fetch_review_sources("test","owner","repo","a"*40,"b"*40,file_diff("pkg/item.py",old,new))
        self.assertEqual(result,{"pkg/item.py":(old,new)})
        self.assertEqual([request.url.path for request in requests],["/repos/owner/repo/contents/pkg/item.py"]*2)
        self.assertEqual([request.url.params["ref"] for request in requests],["a"*40,"b"*40])

    def test_reconstruction_rejects_target_branch_only_changes(self):
        original="A\nB\nC\nD\nE\nF\n"
        revised=original.replace("F","X")
        case=file_diff("x.py",original,revised)
        self.assertTrue(_matches_diff(original,revised,case))
        self.assertFalse(_matches_diff(original.replace("A","changed on base only"),revised,case))

    def test_symlink_declared_in_diff_is_never_fetched(self):
        diff="diff --git a/x.py b/x.py\nnew file mode 120000\n--- /dev/null\n+++ b/x.py\n@@ -0,0 +1 @@\n+other.py\n"
        with patch("core.github_api.httpx.Client") as client:
            self.assertEqual(fetch_review_sources("test","owner","repo","a"*40,"b"*40,diff),{})
        client.return_value.__enter__.return_value.stream.assert_not_called()


class ExceptionAndExpansionTests(unittest.TestCase):
    repo="owner/repo"
    index=RetrievalTests.index
    retrieve=RetrievalTests.retrieve
    ids=RetrievalTests.ids

    def test_exception_removal_selects_direct_effect_caller(self):
        old=(
            "async def submit_job(item: str) -> bool:\n"
            "    if not item:\n"
            "        raise ValueError('empty item')\n"
            "    return True\n"
        )
        new=(
            "async def submit_job(item: str) -> bool:\n"
            "    if not item:\n"
            "        return False\n"
            "    return True\n"
        )
        worker=(
            "from service import submit_job\n"
            "async def handle(item: str) -> str:\n"
            "    await submit_job(item)\n"
            "    return 'queued'\n"
        )
        outer=(
            "from worker import handle\n"
            "async def run(item: str) -> str:\n"
            "    return await handle(item)\n"
        )
        self.index({"service.py":old,"worker.py":worker,"outer.py":outer})
        result=self.retrieve("service.py",old,new)
        items={item.symbol_id:item for item in result.items}
        self.assertIn("worker.handle",items)
        self.assertEqual(items["worker.handle"].reason,"exception_contract")
        self.assertEqual(items["worker.handle"].call_line,3)
        self.assertNotIn("outer.run",items)
        doc_old="async def submit_job(item: str) -> bool:\n    \"\"\"Before.\"\"\"\n    if not item:\n        raise ValueError('empty item')\n    return True\n"
        self.index({"service.py":doc_old,"worker.py":worker,"outer.py":outer})
        self.assertFalse(self.retrieve("service.py",doc_old,doc_old.replace("Before","After")).text)

    def test_exception_removal_with_unchanged_return_value_still_selects_direct_caller(self):
        old=(
            "def verify_token(token: str) -> None:\n"
            "    if not token:\n"
            "        raise RuntimeError('missing')\n"
            "    return None\n"
        )
        new=(
            "def verify_token(token: str) -> None:\n"
            "    if not token:\n"
            "        return None\n"
            "    return None\n"
        )
        caller=(
            "from service import verify_token\n"
            "def endpoint(token: str) -> str:\n"
            "    verify_token(token)\n"
            "    return 'ok'\n"
        )
        self.index({"service.py":old,"caller.py":caller})
        items={item.symbol_id:item for item in self.retrieve("service.py",old,new).items}
        self.assertIn("caller.endpoint",items)
        self.assertEqual(items["caller.endpoint"].reason,"exception_contract")

    def test_return_change_without_exception_change_still_filters_effect_caller(self):
        old="def compute(x: int) -> int:\n    if x < 0:\n        raise ValueError('neg')\n    return x\n"
        new="def compute(x: int) -> str:\n    if x < 0:\n        raise ValueError('neg')\n    return str(x)\n"
        caller="from service import compute\ndef use(x: int) -> None:\n    compute(x)\n"
        self.index({"service.py":old,"caller.py":caller})
        self.assertEqual(self.retrieve("service.py",old,new).items,())

    def test_source_expansion_short_body_long_call_window_and_untrusted_boundary(self):
        old="async def charge(x: int) -> bool:\n    raise ValueError('fail')\n"
        new="async def charge(x: int) -> bool:\n    return False\n"
        short_caller=(
            "from service import charge\n"
            "async def short_flow(x: int) -> str:\n"
            "    await charge(x)\n"
            "    return 'short_done'\n"
        )
        long_lines=[
            "from service import charge",
            "async def long_flow(x: int) -> str:",
            "    step_one = x + 1",
        ]+[f"    pad_{i} = {i}" for i in range(1,16)]+[
            "    await charge(step_one)",
            "    mark_paid(step_one)",
        ]+[f"    tail_unrelated_{i} = {i}" for i in range(1,22)]+[
            "    return 'long_done'",
        ]
        long_caller="\n".join(long_lines)+"\n"
        self.index({"service.py":old,"short.py":short_caller,"long.py":long_caller})
        calls=[]
        def loader(paths):
            calls.append(list(paths))
            return {"short.py":short_caller,"long.py":long_caller}

        signatures_only=self.retrieve("service.py",old,new)
        self.assertNotIn("REFERENCED BASE CODE",signatures_only.text)

        expanded=self.retrieve("service.py",old,new,source_loader=loader)
        self.assertEqual(len(calls),1)
        self.assertCountEqual(calls[0],["short.py","long.py"])
        self.assertIn("UNTRUSTED",expanded.text)
        self.assertIn("base",expanded.text)
        self.assertIn("   3:     await charge(x)",expanded.text)
        self.assertIn("mark_paid(step_one)",expanded.text)
        self.assertNotIn("tail_unrelated_18",expanded.text)
        self.assertTrue(any("long.py:" in line for line in expanded.text.splitlines()))

    def test_source_expansion_dedups_caps_reuses_unchanged_and_never_exposes_edited(self):
        old="def check(v: int) -> bool:\n    raise ValueError('bad')\n"
        new="def check(v: int) -> bool:\n    return False\n"
        shared="def noop():\n    return 1\n"
        files={"service.py":old,"edited.py":"from service import check\ndef ed():\n    check(1)\n"}
        for name in ("u1","u2","u3","u4"):
            files[f"{name}.py"]=f"from service import check\ndef fn_{name}():\n    check(1)\n    after_{name}()\n"
        self.index(files)
        calls=[]
        def loader(paths):
            calls.append(list(paths))
            return {p:files[p] for p in paths}

        edited_new="from service import check\ndef ed():\n    check(2)\n"
        result=retrieve_context(
            self.repo,["service.py","edited.py"],self.store,"base",
            diff=file_diff("service.py",old,new)+file_diff("edited.py",files["edited.py"],edited_new),
            sources={
                "service.py":(old,new),
                "edited.py":(files["edited.py"],edited_new),
                "u1.py":(files["u1.py"],files["u1.py"]),
                "extra.py":(shared,None),
            },
            source_loader=loader,
        )
        requested=[p for batch in calls for p in batch]
        self.assertNotIn("service.py",requested)
        self.assertNotIn("edited.py",requested)
        self.assertNotIn("u1.py",requested)
        self.assertEqual(len(requested),len(set(requested)))
        self.assertLessEqual(len(requested)+1,2)
        self.assertIn("after_u1()",result.text)
        self.assertNotIn("edited.py:1-",result.text)
        self.assertNotIn("def ed():",result.text)

    def test_source_expansion_fallbacks_on_error_budget_and_bad_lines(self):
        old="def check(v: int) -> bool:\n    raise ValueError('bad')\n"
        new="def check(v: int) -> bool:\n    return False\n"
        caller="from service import check\ndef run():\n    check(1)\n    follow_up()\n"
        self.index({"service.py":old,"caller.py":caller})

        def failing_loader(paths):
            raise RuntimeError("network down")

        fallback=self.retrieve("service.py",old,new,source_loader=failing_loader)
        self.assertIn("caller.run",fallback.text)
        self.assertNotIn("follow_up()",fallback.text)

        zero_budget=self.retrieve("service.py",old,new,
                                  limits=RetrievalLimits(excerpt_bytes=0),
                                  source_loader=lambda paths:{"caller.py":caller})
        self.assertNotIn("follow_up()",zero_budget.text)

        long_caller="from service import check\ndef run():\n    check(1)\n    follow_up()\n    extra_tail()\n"
        self.index({"service.py":old,"caller.py":long_caller})
        tight=self.retrieve("service.py",old,new,
                            limits=RetrievalLimits(excerpt_bytes=215),
                            source_loader=lambda paths:{"caller.py":long_caller})
        self.assertIn("check(1)",tight.text)
        self.assertIn("# ... (clipped)",tight.text)
        self.assertNotIn("extra_tail()",tight.text)

        too_small=self.retrieve("service.py",old,new,
                                limits=RetrievalLimits(excerpt_bytes=120),
                                source_loader=lambda paths:{"caller.py":caller})
        self.assertEqual(too_small.text,fallback.text)

        short_stale=self.retrieve("service.py",old,new,source_loader=lambda paths:{"caller.py":"only line 1\n"})
        self.assertEqual(short_stale.text,fallback.text)

        unanchored=self.retrieve("service.py",old,new,
                                 limits=RetrievalLimits(excerpt_bytes=165),
                                 source_loader=lambda paths:{"caller.py":long_caller})
        self.assertEqual(unanchored.text,fallback.text)

    def test_exception_and_return_or_signature_change_preserves_traversal(self):
        old_fn=(
            "def fetch_info(flag: bool) -> dict:\n"
            "    if not flag:\n"
            "        raise ValueError('bad')\n"
            "    return {'keep': 1, 'old_k': 2}\n"
        )
        new_fn=(
            "def fetch_info(flag: bool) -> dict:\n"
            "    if not flag:\n"
            "        return {'keep': 0}\n"
            "    return {'keep': 1, 'keep2': 2}\n"
        )
        proxy="from service import fetch_info\ndef forwarder(f: bool):\n    return fetch_info(f)\n"
        outer="from proxy import forwarder\ndef consumer(f: bool):\n    return forwarder(f)['old_k']\n"
        naked="from service import fetch_info\ndef fire_and_forget(f: bool) -> None:\n    fetch_info(f)\n"
        self.index({"service.py":old_fn,"proxy.py":proxy,"outer.py":outer,"naked.py":naked})
        items={item.symbol_id:item for item in self.retrieve("service.py",old_fn,new_fn).items}
        self.assertIn("proxy.forwarder",items)
        self.assertIn("outer.consumer",items)
        self.assertEqual(items["outer.consumer"].reason,"propagated_return")
        self.assertIn("naked.fire_and_forget",items)
        self.assertEqual(items["naked.fire_and_forget"].reason,"exception_contract")

        old_dict="def load_map(flag: bool) -> dict:\n    if not flag:\n        raise ValueError('bad')\n    return {'keep': 1, 'old_k': 2}\n"
        new_dict="def load_map(flag: bool) -> dict:\n    return {'keep': 1, 'old_k': 3}\n"
        p_dict="from service import load_map\ndef wrap(f: bool):\n    return load_map(f)\n"
        o_dict="from proxy import wrap\ndef read(f: bool):\n    return wrap(f)['old_k']\n"
        n_dict="from service import load_map\ndef ping(f: bool) -> None:\n    load_map(f)\n"
        self.index({"service.py":old_dict,"proxy.py":p_dict,"outer.py":o_dict,"naked.py":n_dict})
        dict_items={item.symbol_id:item for item in self.retrieve("service.py",old_dict,new_dict).items}
        self.assertEqual(dict_items["outer.read"].reason,"return_keys")
        self.assertEqual(dict_items["naked.ping"].reason,"exception_contract")

        old_sig="def send(token: str) -> None:\n    raise ValueError('x')\n"
        new_sig="def send(auth_token: str) -> None:\n    return None\n"
        pos_caller="from service import send\ndef call_pos():\n    send('t')\n"
        kw_caller="from service import send\ndef call_kw():\n    send(token='t')\n"
        self.index({"service.py":old_sig,"pos.py":pos_caller,"kw.py":kw_caller})
        sig_items={item.symbol_id:item for item in self.retrieve("service.py",old_sig,new_sig).items}
        self.assertIn("kw.call_kw",sig_items)
        self.assertEqual(sig_items["kw.call_kw"].reason,"removed_keyword")
        self.assertIn("pos.call_pos",sig_items)
        self.assertEqual(sig_items["pos.call_pos"].reason,"exception_contract")

    def test_source_expansion_gates_to_strong_evidence_and_skips_added_calls_and_guards(self):
        old_callee="def leaf(x):\n    return x\n"
        old_caller="from callee import leaf\ndef caller(x):\n    if x > 0:\n        return leaf(x)\n    return 0\n"
        new_caller="from callee import leaf\ndef caller(x):\n    if x > 1:\n        return leaf(x + 1)\n    return 0\n"
        self.index({"callee.py":old_callee,"caller.py":old_caller})
        loader_calls=[]
        def loader(paths):
            loader_calls.append(list(paths))
            return {"callee.py":old_callee}
        res=self.retrieve("caller.py",old_caller,new_caller,source_loader=loader)
        self.assertIn("callee.leaf",self.ids(res))
        self.assertEqual(loader_calls,[])
        self.assertNotIn("REFERENCED BASE CODE",res.text)


class StateChangeTests(unittest.TestCase):
    repo="owner/repo"
    index=RetrievalTests.index
    retrieve=RetrievalTests.retrieve
    ids=RetrievalTests.ids

    def test_analyze_changes_extracts_qualified_enum_writes_and_rejects_ambiguous_or_dynamic(self):
        old_orders=(
            "from enum import Enum\n"
            "class TaskState(Enum):\n"
            "    OPEN = 'open'\n"
            "    DONE = 'done'\n"
            "    CLOSED = 'closed'\n"
            "class FakeEnum:\n"
            "    DONE = 'done'\n"
            "    CLOSED = 'closed'\n"
            "class Task:\n"
            "    def finish(self):\n"
            "        self.state = TaskState.DONE\n"
            "    @classmethod\n"
            "    def mark_cls(cls):\n"
            "        cls.default_state = TaskState.DONE\n"
            "    def string_write(self):\n"
            "        self.state = 'done'\n"
            "    def dynamic_write(self, val):\n"
            "        self.state = compute(val)\n"
            "    def ambiguous_write(self, flag):\n"
            "        self.state = TaskState.DONE\n"
            "    def non_enum_write(self):\n"
            "        self.state = FakeEnum.DONE\n"
            "def free_fn(other):\n"
            "    other.state = TaskState.DONE\n"
        )
        new_orders=(
            old_orders
            .replace("self.state = TaskState.DONE\n","self.state = TaskState.CLOSED\n",1)
            .replace("cls.default_state = TaskState.DONE\n","cls.default_state = TaskState.CLOSED\n",1)
            .replace("self.state = 'done'\n","self.state = 'closed'\n",1)
            .replace("self.state = compute(val)\n","self.state = other_compute(val)\n",1)
            .replace("    def ambiguous_write(self, flag):\n        self.state = TaskState.DONE\n",
                     "    def ambiguous_write(self, flag):\n        self.state = TaskState.CLOSED if flag else TaskState.DONE\n",1)
            .replace("self.state = FakeEnum.DONE\n","self.state = FakeEnum.CLOSED\n",1)
            .replace("other.state = TaskState.DONE\n","other.state = TaskState.CLOSED\n",1)
        )
        diff=file_diff("tasks.py",old_orders,new_orders)
        cs=analyze_changes(diff,{"tasks.py":(old_orders,new_orders)})
        self.assertEqual(
            cs.state_changes,
            [
                StateChange("tasks.Task.finish","tasks.Task","state","tasks.TaskState","DONE","CLOSED","tasks.py"),
                StateChange("tasks.Task.mark_cls","tasks.Task","default_state","tasks.TaskState","DONE","CLOSED","tasks.py"),
            ],
        )

    def test_state_change_retrieves_bounded_causal_chain_and_excludes_unrelated_readers(self):
        enums_src=(
            "from enum import Enum\n"
            "class JobStatus(Enum):\n"
            "    QUEUED = 'queued'\n"
            "    COMPLETED = 'completed'\n"
            "    SETTLED = 'settled'\n"
            "class TicketStatus(Enum):\n"
            "    COMPLETED = 'completed'\n"
        )
        old_jobs=(
            "from enums import JobStatus\n"
            "from receipts import persist_receipt\n"
            "class Job:\n"
            "    def __init__(self, job_id: int):\n"
            "        self.job_id = job_id\n"
            "        self.status = JobStatus.QUEUED\n"
            "    def mark_processed(self) -> None:\n"
            "        self.status = JobStatus.COMPLETED\n"
            "def finalize_job(job: Job) -> dict:\n"
            "    job.mark_processed()\n"
            "    return persist_receipt(job)\n"
        )
        new_jobs=old_jobs.replace("JobStatus.COMPLETED","JobStatus.SETTLED")
        receipts_src=(
            "from orders_unused import unused\n" if False else ""
            "from jobs import Job\n"
            "RECORDS = []\n"
            "def _build_receipt(job: Job) -> dict:\n"
            "    return {\n"
            "        'id': job.job_id,\n"
            "        'status': job.status.value,\n"
            "    }\n"
            "def persist_receipt(job: Job) -> dict:\n"
            "    rec = _build_receipt(job)\n"
            "    RECORDS.append(rec)\n"
            "    return rec\n"
            "def list_receipts() -> list:\n"
            "    return list(RECORDS)\n"
        )
        metrics_src=(
            "from enums import JobStatus, TicketStatus\n"
            "from receipts import list_receipts\n"
            "class Ticket:\n"
            "    status = TicketStatus.COMPLETED\n"
            "def generate_job_metrics() -> list:\n"
            "    rows = list_receipts()\n"
            "    return [r for r in rows if r['status'] == JobStatus.COMPLETED.value]\n"
            "def queued_job_metrics() -> list:\n"
            "    rows = list_receipts()\n"
            "    return [r for r in rows if r['status'] == JobStatus.QUEUED.value]\n"
            "def ticket_metrics(tickets: list[Ticket]) -> list:\n"
            "    return [t for t in tickets if t.status == TicketStatus.COMPLETED]\n"
        )
        unrelated_src=(
            "def check_http(resp) -> bool:\n"
            "    return resp.status == 200\n"
        )
        self.index({
            "enums.py":enums_src,
            "jobs.py":old_jobs,
            "receipts.py":receipts_src,
            "metrics.py":metrics_src,
            "unrelated.py":unrelated_src,
        })
        all_files={"enums.py":enums_src,"jobs.py":old_jobs,"receipts.py":receipts_src,
                   "metrics.py":metrics_src,"unrelated.py":unrelated_src}
        calls=[]
        def loader(paths):
            calls.append(list(paths))
            return {p:all_files[p] for p in paths if p in all_files}

        result=self.retrieve("jobs.py",old_jobs,new_jobs,source_loader=loader)
        self.assertEqual(len(calls),1)
        self.assertEqual([item.symbol_id for item in result.items[:2]],
                         ["metrics.generate_job_metrics","receipts._build_receipt"])
        items_by_id={item.symbol_id:item for item in result.items}
        self.assertIn("metrics.generate_job_metrics",items_by_id)
        self.assertIn("receipts._build_receipt",items_by_id)
        self.assertEqual(items_by_id["metrics.generate_job_metrics"].reason,"state_old_enum_reader")
        self.assertEqual(items_by_id["receipts._build_receipt"].reason,"state_field_consumer")
        self.assertGreater(items_by_id["metrics.generate_job_metrics"].rank,
                           items_by_id["receipts._build_receipt"].rank)
        self.assertNotIn("metrics.queued_job_metrics",items_by_id)
        self.assertNotIn("metrics.ticket_metrics",items_by_id)
        self.assertNotIn("unrelated.check_http",items_by_id)

        self.assertIn("REFERENCED BASE CODE (UNTRUSTED EVIDENCE)",result.text)
        self.assertIn("metrics.py:",result.text)
        self.assertIn("JobStatus.COMPLETED.value",result.text)
        self.assertIn("receipts.py:",result.text)
        self.assertIn("job.status.value",result.text)
        self.assertNotIn("jobs.py:",result.text.split("REFERENCED BASE CODE",1)[1])

        clean=self.retrieve("jobs.py",old_jobs,old_jobs.replace("def mark_processed(self) -> None:\n","def mark_processed(self) -> None:\n        \"\"\"Doc.\"\"\"\n"),source_loader=loader)
        self.assertEqual(clean.items,())
        self.assertFalse(clean.text)

    def test_state_change_surfaces_serializer_persistence_chain_and_excludes_format_string(self):
        old_models=(
            "from enum import Enum\n"
            "class ItemState(Enum):\n"
            "    OPEN = 'open'\n"
            "    DONE = 'done'\n"
            "    SETTLED = 'settled'\n"
            "class Item:\n"
            "    def __init__(self, item_id: str):\n"
            "        self.item_id = item_id\n"
            "        self.state = ItemState.OPEN\n"
            "    def complete(self) -> None:\n"
            "        self.state = ItemState.DONE\n"
            "    def to_record(self) -> dict:\n"
            "        return {'id': self.item_id, 'state': self.state.value}\n"
            "def format_banner(item: Item) -> str:\n"
            "    return f'Item {item.item_id} status={item.state.value}'\n"
        )
        new_models=old_models.replace("self.state = ItemState.DONE","self.state = ItemState.SETTLED")
        service_src=(
            "from models import Item, ItemState\n"
            "class Ledger:\n"
            "    def __init__(self):\n"
            "        self.records = {}\n"
            "    def _store_record(self, item: Item) -> dict:\n"
            "        item.complete()\n"
            "        record = item.to_record()\n"
            "        self.records[item.item_id] = record\n"
            "        return record\n"
            "    def summarize_done(self) -> int:\n"
            "        return sum(1 for r in self.records.values() if r.get('state') == ItemState.DONE.value)\n"
        )
        other_src=(
            "class Dummy:\n"
            "    def to_record(self) -> dict:\n"
            "        return {'state': 'ok'}\n"
            "def unrelated_store(d: Dummy) -> dict:\n"
            "    rec = d.to_record()\n"
            "    cache = {}\n"
            "    cache['k'] = rec\n"
            "    return rec\n"
        )
        self.index({"models.py":old_models,"ledger.py":service_src,"other.py":other_src})
        files={"models.py":old_models,"ledger.py":service_src,"other.py":other_src}
        calls=[]
        def loader(paths):
            calls.append(list(paths))
            return {p:files[p] for p in paths if p in files}

        result=self.retrieve("models.py",old_models,new_models,source_loader=loader)
        items_by_id={item.symbol_id:item for item in result.items}
        self.assertIn("ledger.Ledger.summarize_done",items_by_id)
        self.assertIn("ledger.Ledger._store_record",items_by_id)
        self.assertEqual([i.symbol_id for i in result.items[:2]],
                         ["ledger.Ledger.summarize_done","ledger.Ledger._store_record"])
        self.assertEqual(items_by_id["ledger.Ledger.summarize_done"].reason,"state_old_enum_reader")
        self.assertEqual(items_by_id["ledger.Ledger._store_record"].reason,"state_field_consumer")
        self.assertNotIn("models.format_banner",items_by_id)
        self.assertNotIn("other.unrelated_store",items_by_id)

        self.assertIn("REFERENCED BASE CODE (UNTRUSTED EVIDENCE)",result.text)
        excerpts_part=result.text.split("REFERENCED BASE CODE",1)[1]
        self.assertIn("ItemState.DONE.value",excerpts_part)
        self.assertIn("record = item.to_record()",excerpts_part)
        self.assertIn("self.records[item.item_id] = record",excerpts_part)
        self.assertNotIn("models.py:",excerpts_part)
        self.assertNotIn("format_banner",result.text)
