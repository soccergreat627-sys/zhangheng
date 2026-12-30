"""Unit tests for the replay guard, scoring and example corpus. No HTTP needed."""

import hashlib
import json
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from .cases import FIXTURES, LIVE, OFFLINE, OLD
from .grade import contains, resolve, score, structure, summarize
from .run import MODEL, ROOT, LocalClient, check_catalog


def fixture_catalog():
    docs = [
        {
            "project": name,
            "raw_sha256": hashlib.sha256((ROOT / (name + ".txt")).read_bytes()).hexdigest(),
        }
        for name in FIXTURES
    ]
    return {"model": "本地阅览模式", "demo": True, "temporary": True, "docs": docs}


def fixture_rows():
    rows = {}
    for name in FIXTURES:
        row = 0
        for line in (ROOT / (name + ".txt")).read_text(encoding="utf8").splitlines():
            parts = line.split("\t")
            if len(parts) > 1:
                row += 1
            for col, text in enumerate(parts, 1):
                uid = len(rows) + 1
                rows[uid] = {
                    "id": uid,
                    "doc": {"key": name},
                    "cell": (1, row, col) if len(parts) > 1 else None,
                    "text": text,
                }
    return rows


def reply(case, rows):
    targets = resolve(case, rows)
    return {
        "context": {"project": case.project},
        "status": "answered",
        "answer": " ".join(f"{v}[{i}]" for i, (_, v) in enumerate(case.facts, 1)),
        "citations": [
            {"n": n, "id": uid, "project": case.project, "text": rows[uid]["text"]}
            for n, uid in enumerate(targets, 1)
        ],
        "model_calls": 1,
        "tokens": 123,
        "ranking": [targets],
    }


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.rows = fixture_rows()

    def test_only_loopback(self):
        LocalClient("http://127.0.0.1:16819")
        for bad in (
            "http://example.invalid:1",
            "http://127.0.0.1:1/path",
            "http://user@127.0.0.1:2",
        ):
            with self.assertRaises(ValueError):
                LocalClient(bad)

    def test_corpus_guard(self):
        catalog = fixture_catalog()
        check_catalog(catalog, False)
        check_catalog(dict(catalog, model=MODEL), True)
        for changed in ({"demo": False}, {"temporary": False}, {"model": MODEL}, {"docs": []}):
            with self.assertRaises(ValueError):
                check_catalog({**catalog, **changed}, False)
        catalog["docs"][0]["raw_sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            check_catalog(dict(catalog, model=MODEL), True)

    @patch("benchmark.run.http.client.HTTPConnection")
    def test_replay_pins_mode_and_service(self, connection):
        client = LocalClient("http://127.0.0.1:16819")
        transport = connection.return_value
        response = transport.getresponse.return_value
        response.status = 200
        with self.assertRaises(ValueError):
            client("ask", {"question": "第四条原文"})
        transport.request.assert_not_called()
        for token in ("invalid", "a" * 32, "b" * 32):
            response.read.return_value = json.dumps({"snapshot": token}).encode()
            if token == "a" * 32:
                client("catalog")
                client("ask", {"question": "第四条原文"})
                headers = transport.request.call_args.kwargs["headers"]
                self.assertEqual(headers["X-ZH-Mode"], "offline")
                self.assertEqual(headers["X-ZH-Snapshot"], token)
            else:
                with self.assertRaises(ValueError):
                    client("catalog")

    def test_ground_truth(self):
        for suite in OFFLINE, LIVE:
            for turns in suite.values():
                for case in turns:
                    with self.subTest(case=case.question):
                        self.assertEqual(len(case.facts), len(resolve(case, self.rows)))

    def test_captured_previous_article(self):
        source = {OLD: "第一章 总则\n第一条 适用范围\n第二条 项目管理"}
        rows = {
            1: dict(doc={"key": OLD}, kind="section", text="第一章 总则", path="第一章 总则"),
            2: dict(
                doc={"key": OLD},
                kind="article",
                text="第一条 适用范围",
                article="第1条",
                path="第一章 总则 / 第1条",
            ),
            3: dict(
                doc={"key": OLD},
                kind="text",
                text="第二条 项目管理",
                article="第1条",
                path="第一章 总则 / 第1条",
            ),
        }
        self.assertEqual(structure(source, rows)["article"], {"matched": 1, "expected": 2})

    def test_numbers(self):
        self.assertTrue(contains("共 １２ 个", "12个"))
        self.assertFalse(contains("12个", "2个"))
        self.assertFalse(contains("3.2个", "2个"))

    def test_cells_and_citations(self):
        case = LIVE["tables"][1]
        data = reply(case, self.rows)
        ok = score(case, data, self.rows)
        self.assertTrue(ok["passed"])
        self.assertTrue(ok["all_evidence_at_5"])
        data["answer"] = "200元[1] 12个[2] 45分钟[3]"
        self.assertEqual(score(case, data, self.rows)["hits"], 1)
        data["answer"] = "200元[2] 12个[1] 45分钟[3]"
        self.assertIn("order", score(case, data, self.rows)["failed_checks"])
        data["citations"][0]["project"] = OLD
        self.assertTrue(score(case, data, self.rows)["wrong_file"])
        data["citations"][0].update(project=case.project, text="改写过的原文")
        self.assertIn("citations", score(case, data, self.rows)["failed_checks"])

    def test_shared_article(self):
        case = LIVE["conditions"][1]
        data = reply(case, self.rows)
        data["citations"] = data["citations"][:1]
        data["answer"] = "2个工作日[1] 3小时[1] 2次[1]"
        self.assertTrue(score(case, data, self.rows)["passed"])
        data["answer"] = "2个工作日→其他[1] 3小时[1] 2次[1]"
        self.assertEqual(score(case, data, self.rows)["hits"], 2)

    def test_abstention_and_invalid_are_distinct(self):
        case = LIVE["tables"][-1]
        data = reply(case, self.rows)
        valid = score(case, dict(data, status="abstained"), self.rows)
        invalid = score(case, dict(data, status="invalid"), self.rows)
        self.assertTrue(valid["passed"])
        self.assertFalse(invalid["passed"])
        report = summarize([dict(valid, http_ms=1), dict(invalid, http_ms=2)])
        self.assertEqual(report["http_ms"], {"p50": 1, "p95": 2})
        self.assertEqual(report["invalid"], 1)
        self.assertEqual(report["ranked"], 0)

    @unittest.skipUnless(find_spec("docx"), "DOCX conversion requires python-docx")
    def test_docx_round_trip(self):
        from docx import Document

        from examples.make_docx import convert

        with TemporaryDirectory(dir=Path(__file__).parent) as temp:
            for source in ROOT.glob("*.txt"):
                target = Path(temp) / (source.stem + ".docx")
                convert(source, target)
                doc = Document(target)
                lines = source.read_text(encoding="utf8").splitlines()
                self.assertEqual(
                    [p.text for p in doc.paragraphs],
                    [s for s in lines if "\t" not in s and s.strip()],
                )
                self.assertEqual(
                    [[c.text for c in row.cells] for t in doc.tables for row in t.rows],
                    [s.split("\t") for s in lines if "\t" in s],
                )
                with self.assertRaises(FileExistsError):
                    convert(source, target)


if __name__ == "__main__":
    unittest.main()
