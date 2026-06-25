import tree_sitter_python as tspython
from tree_sitter import Language, Parser
import os
import requests
from dotenv import load_dotenv
import logging
from reviewer import API_KEY, ReviewError,LLMResponseError,ReviewResult

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

PY_LANGUAGE = Language(tspython.language())
parser = Parser(PY_LANGUAGE)

load_dotenv()

API_KEY=os.getenv("AI_AGENT_KEY")
URL=os.getenv("URL")

def find_calls(node, code):
    calls = []
    if node.type == "call":
        func_node = node.child_by_field_name("function")
        if func_node:
            name = code[func_node.start_byte:func_node.end_byte].decode()
            calls.append(name)
    for child in node.children:
        calls.extend(find_calls(child, code))
    return calls

def get_docstring(body_node, code):
    if not body_node:
        return None
    for child in body_node.children:
        if child.type == "expression_statement":
            for subchild in child.children:
                if subchild.type == "string":
                    raw = code[subchild.start_byte:subchild.end_byte].decode()
                    return raw.strip('"\' \n').strip('"""').strip("'''").strip()
    return None

def get_python_files(root_dir):
    py_files = []
    for dirpath, _, filenames in os.walk(root_dir):
        if "__pycache__" in dirpath or ".git" in dirpath:
            continue
        for f in filenames:
            if f.endswith(".py"):
                py_files.append(os.path.join(dirpath, f))
    return py_files

def build_registry(all_functions):
    registry = {}
    for f in all_functions:
        registry[f["name"]] = f["file"]
    return registry

def build_global_graph(all_functions, registry):
    edges = []
    for f in all_functions:
        for called in f["calls"]:
            if called in registry:
                edges.append({
                    "from": f["name"],
                    "from_file": f["file"],
                    "to": called,
                    "to_file": registry[called]
                })
    return edges

def generate_docstring(body_node, code):
    prompt=f"""Given this Python function, write a single sentence describing what it does. Return only the sentence, nothing else. {code}"""
    response=""
    if not URL or not API_KEY:
        logger.error(
            "LLM request cannot be sent because URL or AI_AGENT_KEY is missing"
        )
        return ReviewResult(success=False, error="LLM configuration is missing")

    headers = {"Content-Type": "application/json"}
    payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    try:
        response = requests.post(
            f"{URL}?key={API_KEY}", headers=headers, json=payload, timeout=30
        )
        response.raise_for_status()
    except (ReviewError, LLMResponseError) as e:
        logger.error(e)
        return ReviewResult(success=False, error=str(e))
    return ReviewResult(success=True, error=None, raw_response=response.json())

def parse_file(filepath):
    with open(filepath, "rb") as f:
        code = f.read()
    tree = parser.parse(code)
    root = tree.root_node

    functions = []
    
    for node in root.children:
        if node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            name = code[name_node.start_byte:name_node.end_byte].decode()
            body_node = node.child_by_field_name("body")
            calls = find_calls(body_node, code) if body_node else []
            docstring = get_docstring(body_node, code) if body_node else None
            functions.append({"name": name, "file": filepath, "calls": calls, "docstring": docstring, "start_file": node.start_point[0]+1})
            if functions[-1][docstring] is None:
                
    return functions

def build_graph(functions):
    names = {f["name"] for f in functions}
    edges = []
    for f in functions:
        for called in f["calls"]:
            if called in names:
                edges.append((f["name"], called))
    return edges

if __name__ == "__main__":
    files = get_python_files("C:/Lakshin/projects/codin-cool")
    all_functions = []
    for filepath in files:
        all_functions.extend(parse_file(filepath))

    registry = build_registry(all_functions)
    edges = build_global_graph(all_functions, registry)

    print(f"Found {len(all_functions)} functions across {len(files)} files")
    print(f"Found {len(edges)} edges")
    for e in edges[:10]:
        print(e)