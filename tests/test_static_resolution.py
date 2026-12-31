from textwrap import dedent
from unittest import TestCase

from arch.graph import analyze_source, build_global_graph, build_registry, parse_source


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
