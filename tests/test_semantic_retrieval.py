import difflib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
import mongomock

from arch.sot import SourceOfTruthStore, index_repository
from arch.sot.retrieval import RetrievalLimits, retrieve_context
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
