"""Guard the module boundary and contract for previously stored sessions."""

import ast
import json
import re
import zlib
from pathlib import Path

from engine.graph.runtime import Agent, Store
from engine.graph.workflow import compile_workflow
from engine.memory.journal import DEFAULT, Budget, Ledger
from engine.memory.records import unpack
from engine.routing.router import DocumentRouter

ROOT = Path(__file__).resolve().parents[1]


def test_import_boundaries():
    # No bootstrap that relies on putting the engine itself on sys.path.
    sources = [ROOT / "launch.py", ROOT / "public_ingest.py"]
    sources.extend((ROOT / "engine").rglob("*.py"))
    for file in sources:
        assert not re.search(r"[a-z]\d+$", file.stem), file
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute):
                assert ast.unparse(node) != "sys.path", file
            if isinstance(node, ast.ImportFrom):
                assert node.module != "benchmark" and not (node.module or "").startswith(
                    "benchmark."
                ), file
            if isinstance(node, ast.Import):
                assert all(alias.name.split(".")[0] != "benchmark" for alias in node.names), file


def test_direct_runtime_contracts():
    for service in (Agent, Store, DocumentRouter, Ledger):
        assert service.__bases__ == (object,)
    assert Budget() == DEFAULT
    graph = compile_workflow().get_graph()
    assert {
        "remember",
        "partition",
        "gather",
        "expand",
        "attribute",
        "validate",
        "reconcile",
        "publish",
        "verify",
        "commit",
    } <= graph.nodes.keys()


def test_read_legacy_event_without_changing_quoted_text():
    legacy = {
        "question": "overview682",
        "context": {
            "axes64": ["预约人数"],
            "slots62": ["预约人数"],
            "ref67": 3,
            "file65": {"channel": "declaration68", "retained682": "借用办法"},
            "pending65": {"offered682": ["借用办法"]},
            "overview682": {"original": "file65"},
        },
        "citations": [{"text": "slots62"}],
    }
    result = unpack(zlib.compress(json.dumps(legacy).encode()))
    assert result["question"] == "overview682"
    assert result["context"] == {
        "question_facets": ["预约人数"],
        "reference_turn": 3,
        "scope_decision": {"channel": "explicit_declaration", "retained_project": "借用办法"},
        "pending_scope": {"offered_projects": ["借用办法"]},
        "overview": {"original": "file65"},
    }
    assert result["citations"] == legacy["citations"]
