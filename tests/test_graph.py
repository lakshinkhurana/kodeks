import json
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from arch.graph import analyze_project, generate_docstrings

FIXTURES = Path(__file__).parent / "fixtures_graph"

class GraphTests(unittest.TestCase):
    def test_resolves_local_method_and_import_calls(self):
        graph = analyze_project(FIXTURES)
        nodes, pairs = {x["id"]: x for x in graph["functions"]}, {(x["from"], x["to"]) for x in graph["edges"]}
        self.assertEqual(nodes["service.helper"]["docstring"], "Return a value.")
        self.assertTrue({("service.Worker.run", "service.helper"), ("service.Worker.run", "service.Worker.local"), ("service.Worker.run", "helpers.external")} <= pairs)
    def test_resolves_aliased_and_dotted_imports_before_name_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            (root / "pkg" / "module.py").write_text("def add(): pass\n")
            (root / "helpers.py").write_text("def add(): pass\n")
            (root / "app.py").write_text(
                "from helpers import add as inc\nimport pkg.module\n"
                "def run():\n    inc()\n    pkg.module.add()\n"
            )
            pairs = {(e["from"], e["to"]) for e in analyze_project(root)["edges"]}
        self.assertIn(("app.run", "helpers.add"), pairs)
        self.assertIn(("app.run", "pkg.module.add"), pairs)

    def test_docstring_request_retries_rate_limit(self):
        class Response:
            def __init__(self, status, data=None): self.status_code, self.data, self.headers = status, data, {"Retry-After": "0"}
            def raise_for_status(self):
                if self.status_code >= 400: raise __import__("httpx").HTTPError("error")
            def json(self): return self.data
        replies = [Response(429), Response(200, {"candidates": [{"content": {"parts": [{"text": json.dumps({"app.work": "Does work."})}]}}]})]
        with patch("arch.graph.URL", "https://example.invalid"), patch("arch.graph.API_KEY", "key"):
            result = generate_docstrings([{"id": "app.work", "source": "def work(): pass"}], post=lambda *a, **k: replies.pop(0), sleep=lambda _: None)
        self.assertEqual(result, {"app.work": "Does work."})
    def test_result_is_json_serializable(self):
        graph = analyze_project(FIXTURES)
        self.assertIn("app.b", [edge["to"] for edge in json.loads(json.dumps(graph))["edges"]])
if __name__ == "__main__": unittest.main()