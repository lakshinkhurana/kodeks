import os
import tempfile
from pathlib import Path
from textwrap import dedent
from unittest import TestCase
from unittest.mock import patch

from arch.graph import (
    analyze_file,
    analyze_project,
    analyze_source,
    build_global_graph,
    build_registry,
    get_python_files,
    parse_source,
    resolve_aliases,
)


def graph(sources):
    analyses = [analyze_source(dedent(contents), path) for path, contents in sources.items()]
    functions = [function for module in analyses for function in module["functions"]]
    return build_global_graph(functions, build_registry(functions, modules=analyses))


class StaticResolutionTests(TestCase):
    def test_relative_module_alias_and_reexport_are_qualified(self):
        edges = graph({
            "pkg/billing.py": "def quote(): pass",
            "pkg/legacy.py": "def quote(): pass",
            "pkg/__init__.py": "from .billing import quote as tariff",
            "pkg/run.py": """
                import pkg.billing as invoice
                from .legacy import quote as old_quote
                from . import tariff
                def run():
                    tariff()
                    old_quote()
                    invoice.quote()
                """,
        })
        self.assertEqual([(e["from"], e["to"]) for e in edges], [
            ("pkg.run.run", "pkg.billing.quote"),
            ("pkg.run.run", "pkg.legacy.quote"),
            ("pkg.run.run", "pkg.billing.quote"),
        ])

    def test_unbound_names_and_shadowed_imports_never_guess(self):
        edges = graph({
            "pkg/other.py": "def sole(): pass\ndef process(): pass",
            "pkg/run.py": """
                from .other import process
                def run(process):
                    process()
                    sole()
                def conditional(flag):
                    if flag:
                        from .other import process
                    else:
                        process = 10
                    process()
                def late_local():
                    process()
                    process = None
                def local_alias():
                    from .other import process as run
                    run()
                """,
        })
        self.assertEqual([(e["from"], e["to"]) for e in edges], [
            ("pkg.run.local_alias", "pkg.other.process"),
        ])

    def test_inheritance_mro_super_and_annotated_receivers(self):
        edges = graph({
            "framework.py": """
                class Shared:
                    def __init__(self): pass
                    def price(self): return self.rounded()
                    def rounded(self): return 1
                class Left(Shared): pass
                class Right(Shared):
                    def rounded(self): return 2
                """,
            "billing.py": """
                from framework import Left, Right

                class Invoice(Left, Right):
                    def total(self):
                        return self.price() + self.rounded() + super().rounded()

                def run():
                    invoice: Invoice = Invoice()
                    return invoice.total()
                """,
        })
        calls = {(edge["from"], edge["to"], edge["confidence"]) for edge in edges}
        self.assertEqual(calls, {
            ("framework.Shared.price", "framework.Shared.rounded", "qualified"),
            ("billing.Invoice.total", "framework.Shared.price", "inherited"),
            ("billing.Invoice.total", "framework.Right.rounded", "inherited"),
            ("billing.run", "framework.Shared.__init__", "inherited"),
            ("billing.run", "billing.Invoice.total", "qualified"),
        })
        self.assertEqual(sum(e["to"] == "framework.Right.rounded" for e in edges), 2)

    def test_unknown_base_does_not_guess_inherited_mro(self):
        edges = graph({
            "framework.py": "class Local:\n    def price(self): pass",
            "billing.py": """
                from vendor import Unknown
                from framework import Local
                class Invoice(Unknown, Local):
                    def run(self):
                        self.price()
                """,
        })
        self.assertEqual(edges, [])

    def test_constructor_fields_and_annotated_iterations(self):
        edges = graph({
            "billing.py": """
                class Discount:
                    def value(self): return 1
                class Line:
                    def charge(self): return 3
                class Invoice:
                    lines: list[Line]
                    def __init__(self, discount: Discount | None = None):
                        self.discount = discount or Discount()
                    def total(self):
                        return sum(item.charge() for item in self.lines) - self.discount.value()
                """,
        })
        self.assertEqual({(e["from"], e["to"]) for e in edges}, {
            ("billing.Invoice.total", "billing.Line.charge"),
            ("billing.Invoice.total", "billing.Discount.value"),
        })

    def test_shape_digest_and_consumed_contract_metadata(self):
        old = """
            from pricing import quote as total
            async def checkout():
                costs = await total(100, coupon="member")
                return costs["net"]
            """
        first = analyze_source(dedent(old), "checkout.py")
        second = analyze_source(dedent(old.replace("100", "200")), "checkout.py")
        site = first["functions"][0]["call_sites"][0]
        self.assertEqual(site["expression"], "total")
        self.assertIn("pricing.quote", site["candidates"])
        self.assertEqual(site["keywords"], ["coupon"])
        self.assertEqual(site["positional_count"], 1)
        self.assertEqual(site["result_keys"], ["net"])
        self.assertEqual(site["usage"], "return")
        self.assertTrue(site["awaited"])
        self.assertNotEqual(site["fingerprint"], second["functions"][0]["call_sites"][0]["fingerprint"])
        self.assertIn("checkout.checkout", first["definitions"])

    def test_lambda_does_not_inherit_parent_bindings(self):
        self.assertEqual(graph({
            "target.py": "def send(): pass",
            "use.py": """
                from target import send
                def later():
                    return lambda send: send()
                """,
        }), [])

    def test_duplicate_local_names_require_unique_qualified_identity(self):
        self.assertEqual(graph({
            "billing.py": """
                def work(): return 1
                def work(): return 2
                def launch(): return work()
                """,
        }), [])

    def test_parse_source_and_module_calls_keep_repository_identity(self):
        source = "from .model import make\nthing = make(kind='standard')\ndef work(): pass\n"
        functions = parse_source(source,"pkg/api.py")
        self.assertEqual(functions[0]["id"],"pkg.api.work")
        result = analyze_source(source, "pkg/api.py")
        self.assertEqual(result["module_calls"][0]["target"],"pkg.model.make")
        self.assertEqual(result["module_calls"][0]["keywords"],["kind"])

    def test_rebound_attribute_does_not_reuse_class_annotation(self):
        edges = graph({
            "billing.py": """
                class Gateway:
                    def send(self): pass
                class Invoice:
                    gateway: Gateway
                    def submit(self, service):
                        self.gateway = service
                        self.gateway.send()
                """,
        })
        self.assertEqual(edges, [])

    def test_source_segments_preserve_utf8_and_crlf(self):
        source = 'def café():\r\n    return "✓"\r\n'
        result = parse_source(source, "billing.py")
        self.assertEqual(result[0]["source"], source.removesuffix("\r\n"))

    def test_result_flow_follows_ordered_single_assignments_into_returned_dict(self):
        src = dedent("""
            from payments import capture
            def process():
                amount = capture(3)
                display = amount + 0
                receipt = {"amount": display}
                return receipt

            def overwritten():
                amount = capture(3)
                amount = 0
                receipt = {"amount": amount}
                return receipt

            def shadowed_comprehension():
                amount = capture(3)
                return [amount for amount in (1, 2)]
            """)
        sites = {f["name"]:f["call_sites"][0] for f in parse_source(src,"order.py")}
        self.assertEqual(sites["process"]["usage"],"return")
        self.assertEqual(sites["overwritten"]["usage"],"value")
        self.assertEqual(sites["shadowed_comprehension"]["usage"],"value")

    def test_usage_effect_awaited_and_delivery_metadata(self):
        src = dedent("""
            async def value():
                return {"k": 1}

            def helper():
                return " ok "

            def sink(x):
                return x

            async def async_sink(x):
                return x

            def standalone_calls():
                helper()
                sink(helper())
                helper().strip()

            async def awaited_calls():
                await value()
                sink(await value())
                await async_sink(helper())

            def forwarding_direct():
                return helper()

            async def forwarding_await():
                return await value()

            def forwarding_chain(flag):
                x = helper()
                y = x
                if flag:
                    return y
                return None

            def non_forwarded_cases(flag):
                a = helper()
                b = a + "!"
                if flag:
                    return b
                c = value()
                if flag is None:
                    return {"c": c}
                return helper()["k"]

            def mixed_chain_not_forwarded(flag):
                x = value()
                y = x
                if flag:
                    return y
                return x["k"]

            def mixed_derived_not_forwarded(flag):
                x = helper()
                z = x + "!"
                if flag:
                    return x
                return z

            def param_conditional_not_forwarded(x, flag):
                if flag:
                    x = helper()
                return x

            def unpack_leak(flag):
                x = helper()
                a, b = x
                if flag:
                    return a
                return x

            def walrus_leak(flag):
                x = helper()
                if (y := x + "!"):
                    if flag:
                        return y
                return x

            def for_leak(flag):
                x = helper()
                for item in x:
                    if flag:
                        return item
                return x

            def with_leak(flag):
                x = helper()
                with x as ctx:
                    if flag:
                        return ctx
                return x

            def match_leak(flag):
                x = helper()
                match x:
                    case [y, *rest]:
                        if flag:
                            return y
                        if flag is None:
                            return rest
                return x

            def subscript_store_leak(flag):
                x = helper()
                d = {}
                d["k"] = x
                if flag:
                    return d
                return x

            def import_overwrite():
                x = helper()
                y = x
                import math as y
                return y
            """)
        funcs = {f["name"]: f for f in parse_source(src, "flow.py")}

        # standalone_calls
        sc = funcs["standalone_calls"]["call_sites"]
        self.assertEqual([(s["expression"], s["usage"]) for s in sc], [
            ("helper", "effect"),
            ("sink", "effect"),
            ("helper", "value"),
            ("helper().strip", "effect"),
            ("helper", "value"),
        ])
        for s in sc:
            self.assertNotIn("delivery", s)

        # awaited_calls
        ac = funcs["awaited_calls"]["call_sites"]
        self.assertEqual([(s["expression"], s["usage"], s["awaited"]) for s in ac], [
            ("value", "effect", True),
            ("sink", "effect", False),
            ("value", "value", True),
            ("async_sink", "effect", True),
            ("helper", "value", False),
        ])

        # forwarding
        self.assertEqual(funcs["forwarding_direct"]["call_sites"][0]["delivery"], "forwarded")
        self.assertEqual(funcs["forwarding_await"]["call_sites"][0]["delivery"], "forwarded")
        self.assertTrue(funcs["forwarding_await"]["call_sites"][0]["awaited"])
        self.assertEqual(funcs["forwarding_chain"]["call_sites"][0]["delivery"], "forwarded")

        # non-forwarded cases omit delivery
        for name in (
            "non_forwarded_cases",
            "mixed_chain_not_forwarded",
            "mixed_derived_not_forwarded",
            "param_conditional_not_forwarded",
            "unpack_leak",
            "walrus_leak",
            "for_leak",
            "with_leak",
            "match_leak",
            "subscript_store_leak",
            "import_overwrite",
        ):
            for site in funcs[name]["call_sites"]:
                self.assertNotIn("delivery", site, f"{name}: {site}")

        # edges carry delivery only when present
        edges = graph({"flow.py": src})
        by_from = {}
        for e in edges:
            by_from.setdefault(e["from"], []).append(e)
        self.assertEqual(by_from["flow.forwarding_direct"][0].get("delivery"), "forwarded")
        self.assertEqual(by_from["flow.forwarding_chain"][0].get("delivery"), "forwarded")
        for e in by_from["flow.non_forwarded_cases"]:
            self.assertNotIn("delivery", e)

    def test_analyze_source_lexical_paths_and_root_containment(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside = tmp_path / "outside"
            outside.mkdir()
            work = tmp_path / "work"
            work.mkdir()
            (work / "pkg").symlink_to(outside)
            work_link = tmp_path / "work_link"
            work_link.symlink_to(work)

            prev_cwd = os.getcwd()
            try:
                os.chdir(work_link)
                res = analyze_source("def f(): pass\n", "pkg/sub/../api.py")
            finally:
                os.chdir(prev_cwd)

            fn = res["functions"][0]
            self.assertEqual(fn["id"], "pkg.api.f")
            self.assertEqual(fn["module"], "pkg.api")
            self.assertEqual(fn["rel_file"], "pkg/api.py")
            self.assertEqual(fn["file"], "pkg/api.py")

        for bad in ("", ".", "./", "../outside.py", "pkg/../../outside.py", "pkg/.."):
            with self.assertRaises(ValueError, msg=bad):
                analyze_source("def f(): pass\n", bad)

        for bad in ("", ".", "../outside.py", "..\\outside.py", "pkg\\..\\..\\outside.py", "/tmp/other/a.py", "/tmp/repo2/a.py"):
            with self.assertRaises(ValueError, msg=bad):
                analyze_source("def f(): pass\n", bad, root="/tmp/repo")

        ok_bs = analyze_source("def f(): pass\n", "pkg\\..\\inside.py", root="/tmp/repo")
        self.assertEqual(ok_bs["functions"][0]["rel_file"], "inside.py")

        ok = analyze_source("def f(): pass\n", "/tmp/sym_repo/pkg/../pkg/a.py", root="/tmp/sym_repo")
        self.assertEqual(ok["functions"][0]["rel_file"], "pkg/a.py")
        self.assertEqual(ok["functions"][0]["file"], "/tmp/sym_repo/pkg/a.py")

    def test_get_python_files_and_analyze_file_reject_symlinks_and_escapes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            outside = tmp_path / "outside"
            outside.mkdir()
            secret = outside / "secret.py"
            secret.write_text("def leak(): pass\n", encoding="utf-8")

            root = tmp_path / "repo"
            root.mkdir()
            real = root / "real.py"
            real.write_text("def ok(): pass\n", encoding="utf-8")
            sym_out = root / "sym_out.py"
            sym_out.symlink_to(secret)
            sym_in = root / "sym_in.py"
            sym_in.symlink_to(real)
            sym_dir = root / "sym_dir"
            sym_dir.symlink_to(outside)

            files = get_python_files(root)
            self.assertEqual(files, [str(real)])

            orig_read_text = Path.read_text
            with patch.object(Path, "read_text", autospec=True, side_effect=orig_read_text) as spy_read:
                self.assertIsNone(analyze_file(sym_out, root))
                self.assertIsNone(analyze_file(sym_in, root))
                self.assertIsNone(analyze_file("sym_dir/secret.py", root))
                self.assertIsNone(analyze_file("../outside/secret.py", root))
                self.assertIsNone(analyze_file(secret, root))
                self.assertIsNone(analyze_file(sym_out, None))
                self.assertIsNone(analyze_file(real, ""))
                prev_cwd = os.getcwd()
                try:
                    os.chdir(root)
                    self.assertIsNone(analyze_file("sym_out.py", None))
                    self.assertIsNone(analyze_file("sym_dir/secret.py", None))
                finally:
                    os.chdir(prev_cwd)
                self.assertEqual(spy_read.call_count, 0)

            repo_link = tmp_path / "repo_link"
            repo_link.symlink_to(root)
            prev_cwd = os.getcwd()
            try:
                os.chdir(repo_link)
                rel_res = analyze_file("real.py", None)
            finally:
                os.chdir(prev_cwd)
            self.assertIsNotNone(rel_res)
            self.assertEqual(rel_res["functions"][0]["file"], "real.py")
            self.assertEqual(rel_res["functions"][0]["rel_file"], "real.py")

            res = analyze_file(real, root)
            self.assertIsNotNone(res)
            self.assertEqual(res["functions"][0]["id"], "real.ok")
            self.assertEqual(res["functions"][0]["rel_file"], "real.py")

    def test_local_factory_return_typing_and_negative_cases(self):
        edges = graph({
            "models.py": """
                class Client:
                    def fetch(self): pass
                class Other:
                    def ping(self): pass
                """,
            "factories.py": """
                from typing import Any
                from collections import defaultdict
                from models import Client, Other

                def forward_user():
                    return make_annotated().fetch()

                def make_annotated() -> Client:
                    return Client()

                def make_inferred(flag):
                    if flag:
                        return Client()
                    else:
                        return Client()

                def forward_local():
                    return make_inferred(True)

                class Builder:
                    @staticmethod
                    def create():
                        return Client()

                async def async_make() -> Client:
                    return Client()

                def helper():
                    return 1

                def bad_annotation() -> Any:
                    return Client()

                def bad_stdlib() -> defaultdict:
                    return defaultdict(list)

                def bad_local_fn() -> helper:
                    return helper()

                def conditional_implicit(flag):
                    if flag:
                        return Client()

                def ambiguous_return(flag):
                    if flag:
                        return Client()
                    return Other()

                def gen_factory():
                    yield Client()

                def dup_make() -> Client:
                    return Client()

                def dup_make() -> Client:
                    return Client()

                async def run_local():
                    make_inferred(True).fetch()
                    forward_local().fetch()
                    Builder.create().fetch()
                    c = await async_make()
                    c.fetch()
                    (await async_make()).fetch()

                    # Negative cases must not resolve .fetch() / .ping()
                    bad_unawaited = async_make()
                    bad_unawaited.fetch()
                    helper().fetch()
                    bad_annotation().fetch()
                    bad_stdlib().fetch()
                    bad_local_fn().fetch()
                    conditional_implicit(True).fetch()
                    ambiguous_return(True).fetch()
                    gen_factory().fetch()
                    dup_make().fetch()
                """,
            "app.py": """
                from factories import forward_local, async_make
                def cross_module():
                    forward_local().fetch()
                    bad = async_make()
                    bad.fetch()
                """,
        })
        pairs = {(e["from"], e["to"]) for e in edges}
        self.assertIn(("factories.forward_user", "models.Client.fetch"), pairs)
        self.assertIn(("factories.run_local", "models.Client.fetch"), pairs)
        self.assertIn(("app.cross_module", "models.Client.fetch"), pairs)
        # Ensure async_make() unawaited in app.cross_module and negative calls in run_local did NOT produce Client.fetch from wrong sites
        fetch_lines_local = [e["line"] for e in edges if e["from"] == "factories.run_local" and e["to"] == "models.Client.fetch"]
        self.assertEqual(len(fetch_lines_local), 5)
        fetch_lines_app = [e["line"] for e in edges if e["from"] == "app.cross_module" and e["to"] == "models.Client.fetch"]
        self.assertEqual(len(fetch_lines_app), 1)

    def test_cross_module_factory_hop_limit_and_cycles(self):
        # 8 hops succeeds, 9 hops fails, cycle fails
        sources = {"m.py": "class Target:\n    def go(self): pass\n"}
        sources["f0.py"] = "from m import Target\ndef f() -> Target: return Target()\n"
        for i in range(1, 10):
            sources[f"f{i}.py"] = f"from f{i-1} import f as prev\ndef f(): return prev()\n"
        sources["c1.py"] = "from c2 import c as prev\ndef c(): return prev()\n"
        sources["c2.py"] = "from c1 import c as prev\ndef c(): return prev()\n"
        sources["use.py"] = """
            from f7 import f as ok8
            from f8 import f as too_deep9
            from c1 import c as cyc
            def run_ok(): ok8().go()
            def run_deep(): too_deep9().go()
            def run_cyc(): cyc().go()
            """
        pairs = {(e["from"], e["to"]) for e in graph(sources)}
        self.assertIn(("use.run_ok", "m.Target.go"), pairs)
        self.assertNotIn(("use.run_deep", "m.Target.go"), pairs)
        self.assertNotIn(("use.run_cyc", "m.Target.go"), pairs)

    def test_analyze_project_pops_factory_return_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = "class C:\n    def go(self): pass\ndef make() -> C:\n    return C()\ndef use():\n    make().go()\n"
            (root / "m.py").write_text(src)
            raw = analyze_source(src, "m.py")
            make_fn = next(f for f in raw["functions"] if f["name"] == "make")
            self.assertEqual(make_fn["_factory_return"], "m.C")
            res = analyze_project(root)
            self.assertIn(("m.use", "m.C.go"), {(e["from"], e["to"]) for e in res["edges"]})
            for fn in res["functions"]:
                self.assertNotIn("_factory_return", fn)

    def test_resolve_aliases_and_conflicting_exports(self):
        sources = {
            "framework.py": """
                class Base:
                    def inherited(self): pass
                class Left(Base): pass
                class Right(Base):
                    def inherited(self): pass
                class Diamond(Left, Right):
                    def direct(self): pass
                class UnknownBase(MissingBase, Base):
                    def local(self): pass
                class DupMethod(Base):
                    def inherited(self): pass
                    def inherited(self): pass
                """,
            "pkg/__init__.py": """
                from framework import Diamond as PublicDiamond, UnknownBase as PublicUnknown, DupMethod as PublicDup
                from .billing import quote as tariff
                def pkg_fn(): pass
                """,
            "pkg/billing.py": """
                def quote(): pass
                def dup(): pass
                def dup(): pass
                """,
            "pkg/reexport.py": """
                from . import tariff as chained_tariff
                import pkg.billing as bill_mod
                import pkg.other
                """,
            "pkg/other.py": """
                def extra(): pass
                """,
            "app.py": """
                import pkg
                from pkg.reexport import chained_tariff as final_tariff
                """,
        }
        analyses = [analyze_source(dedent(contents), path) for path, contents in sources.items()]
        functions = [f for m in analyses for f in m["functions"]]
        registry = build_registry(functions, modules=analyses)
        aliases = resolve_aliases(functions, registry)

        # Duplicate function must not appear in returned mapping
        self.assertNotIn("pkg.billing.dup", aliases)
        self.assertNotIn("framework.DupMethod.inherited", aliases)

        # Self-ID never included
        for fn_id, fn_aliases in aliases.items():
            self.assertNotIn(fn_id, fn_aliases)

        # Direct & chained re-exports
        self.assertEqual(aliases["pkg.billing.quote"], sorted([
            "pkg.tariff",
            "pkg.reexport.chained_tariff",
            "pkg.reexport.bill_mod.quote",
            "app.final_tariff",
        ]))

        # Re-exported class (direct + valid MRO inherited) & direct inherited method aliases
        self.assertIn("pkg.PublicDiamond.direct", aliases["framework.Diamond.direct"])
        self.assertIn("framework.Diamond.inherited", aliases["framework.Right.inherited"])
        self.assertIn("pkg.PublicDiamond.inherited", aliases["framework.Right.inherited"])
        self.assertIn("framework.Left.inherited", aliases["framework.Base.inherited"])

        # Unknown base class: direct method aliased on re-export, inherited method NOT aliased
        self.assertIn("pkg.PublicUnknown.local", aliases["framework.UnknownBase.local"])
        self.assertNotIn("framework.UnknownBase.inherited", aliases["framework.Base.inherited"])
        self.assertNotIn("pkg.PublicUnknown.inherited", aliases["framework.Base.inherited"])

        # Duplicate local method on DupMethod blocks Base.inherited aliasing
        self.assertNotIn("framework.DupMethod.inherited", aliases["framework.Base.inherited"])
        self.assertNotIn("pkg.PublicDup.inherited", aliases["framework.Base.inherited"])

        # Module re-export without package-root prefix cycles (pkg.reexport.pkg -> pkg must NOT create pkg.reexport.pkg.pkg_fn)
        self.assertIn("app.pkg.pkg_fn", aliases["pkg.pkg_fn"])
        self.assertNotIn("pkg.reexport.pkg.pkg_fn", aliases["pkg.pkg_fn"])

        # Conflicting exports fail closed
        conflict_analyses = [
            analyze_source("def a(): pass\n", "a.py"),
            analyze_source("def b(): pass\n", "b.py"),
            analyze_source("from a import a as shared\n", "c.py"),
            analyze_source("from b import b as shared\n", "c.py"),
            analyze_source("from c import shared\ndef run(): shared()\n", "use.py"),
        ]
        c_funcs = [f for m in conflict_analyses for f in m["functions"]]
        c_reg = build_registry(c_funcs, modules=conflict_analyses)
        self.assertIsNone(c_reg["exports"]["c.shared"])
        self.assertEqual(build_global_graph(c_funcs, c_reg), [])
        c_aliases = resolve_aliases(c_funcs, c_reg)
        self.assertNotIn("c.shared", c_aliases["a.a"])
        self.assertNotIn("c.shared", c_aliases["b.b"])
        self.assertNotIn("use.shared", c_aliases["a.a"])
        self.assertNotIn("use.shared", c_aliases["b.b"])

        # Blocked collisions (symbol IDs, class IDs, module names, and exported slots) and 64-alias cap
        collision_analyses = [
            analyze_source("class Base:\n    def m(self): pass\nclass Sub(Base): pass\n", "base.py"),
            analyze_source("def other(): pass\n", "other.py"),
            analyze_source("from other import other as m\n", "base/Sub.py"),
            analyze_source("from other import other as Sub\n", "base.py"),
        ]
        # Build explicit registry collision check where module/class/symbol names collide
        col_funcs = [f for m in collision_analyses for f in m["functions"]]
        col_reg = build_registry(col_funcs, modules=collision_analyses)
        col_aliases = resolve_aliases(col_funcs, col_reg)
        self.assertNotIn("base.Sub.m", col_aliases["base.Base.m"])
        self.assertNotIn("base.Sub", col_aliases["other.other"])

        cap_sources = {"target.py": "def fn(): pass\n"}
        for i in range(70):
            cap_sources[f"r{i:02d}.py"] = "from target import fn as aliased\n"
        cap_analyses = [analyze_source(s, p) for p, s in cap_sources.items()]
        cap_funcs = [f for m in cap_analyses for f in m["functions"]]
        cap_aliases = resolve_aliases(cap_funcs, build_registry(cap_funcs, modules=cap_analyses))
        self.assertEqual(len(cap_aliases["target.fn"]), 64)
        self.assertEqual(cap_aliases["target.fn"], [f"r{i:02d}.aliased" for i in range(64)])

    def test_index_repository_persists_aliases_and_optional_delivery(self):
        import mongomock
        from arch.sot import SourceOfTruthStore, index_repository

        sources = {
            "framework.py": """
                from external import Missing
                class Base:
                    def inherited(self): pass
                class Sub(Base):
                    def direct(self): pass
                class UnknownSub(Missing, Base):
                    def local(self): pass
                """,
            "pkg/billing.py": """
                def quote(): return 1
                def alt(): return 2
                def dup(): return 3
                def dup(): return 4
                """,
            "pkg/__init__.py": """
                from .billing import quote as tariff
                from framework import Sub as PublicSub, UnknownSub as PublicUnknown
                """,
            "ambiguous.py": """
                from pkg.billing import quote as shared
                """,
            "ambiguous/__init__.py": """
                from pkg.billing import alt as shared
                """,
            "app.py": """
                from pkg import tariff
                def forwarder():
                    return tariff()
                def derived():
                    x = tariff()
                    return x + 1
                def effect():
                    tariff()
                def unknown_callee():
                    missing()
                """,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel_path, content in sources.items():
                path = root / rel_path
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(dedent(content), encoding="utf-8")

            store = SourceOfTruthStore(db=mongomock.MongoClient().test)
            commit_sha = "a" * 40
            index_repository(root, "owner/repo", commit_sha=commit_sha, store=store, repo_id=5)

            symbols = {s.id: s for s in store.get_symbols("owner/repo")}
            self.assertEqual(symbols["pkg.billing.quote"].aliases, ["app.tariff", "pkg.tariff"])
            self.assertEqual(symbols["pkg.billing.alt"].aliases, [])
            self.assertEqual(symbols["pkg.billing.dup"].aliases, [])
            self.assertEqual(
                symbols["framework.Base.inherited"].aliases,
                ["framework.Sub.inherited", "pkg.PublicSub.inherited"],
            )
            self.assertNotIn("framework.UnknownSub.inherited", symbols["framework.Base.inherited"].aliases)
            self.assertNotIn("pkg.PublicUnknown.inherited", symbols["framework.Base.inherited"].aliases)
            self.assertEqual(symbols["framework.Sub.direct"].aliases, ["pkg.PublicSub.direct"])
            self.assertEqual(symbols["framework.UnknownSub.local"].aliases, ["pkg.PublicUnknown.local"])

            edges = {(e.from_symbol, e.to_symbol): e for e in store.get_edges("owner/repo")}
            self.assertEqual(edges[("app.forwarder", "pkg.billing.quote")].call_site.get("delivery"), "forwarded")
            self.assertNotIn("delivery", edges[("app.derived", "pkg.billing.quote")].call_site)
            self.assertNotIn("delivery", edges[("app.effect", "pkg.billing.quote")].call_site)
            self.assertNotIn(("app.unknown_callee", "missing"), edges)
