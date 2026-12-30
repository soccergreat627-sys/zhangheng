"""Real graph and index, synthetic documents and simulated provider replies only.

These check the application contract. They cannot measure FlashX accuracy.
"""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from launch import application

ENGINE = str(Path(__file__).resolve().parents[1] / "engine")
if ENGINE not in sys.path:
    sys.path.insert(0, ENGINE)

from reader67 import Protocol
from settings_zh import MODEL


MANUAL = "云岫研修院仪器借用管理办法"
QUESTION = "研修生个人借用仪器，单次借期多久，同时能借几台，须在领用前几个工作日完成登记？"
PLANNING = """青松试验中心资源规划

第一章 建设安排

第一条 资源指标由专人记录，每年发布汇总统计。

附表 资源建设指标

指标名称\t2024年实际\t2025年目标\t2026年目标
藏书数量\t400册\t600册\t850册
学术报告\t9次\t12次\t20次
专用设备\t1台\t2台\t4台
"""


class SimulatedReader(Protocol):
    """Use the actual request construction and response decoder, stopping at the wire."""

    def __init__(self):
        self.requests = []
        self.reply = None

    def _send(self, body):
        if self.reply is None:
            raise AssertionError("local navigation must not ask for model inference")
        request = json.loads(body)
        if request["model"] != MODEL:
            raise AssertionError("unexpected model")
        payload = json.loads(request["messages"][1]["content"])
        self.requests.append(payload)
        content = json.dumps({"a": self.reply(payload)}, ensure_ascii=False)
        return json.dumps(
            {
                "model": MODEL,
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"total_tokens": 23},
            }
        ).encode()

    def close(self):
        pass


class GraphTests(unittest.TestCase):
    @contextmanager
    def selected(self, title=MANUAL, source=None):
        model = SimulatedReader()
        with (
            patch("transport511.HTTPSConnection", side_effect=AssertionError("no network")),
            patch("reader67.Offline", return_value=model),
            application(temporary=True, source=source) as srv,
        ):
            opened = srv.agent.ask(question=title)
            self.assertEqual(opened["projects"], [title])
            self.assertEqual(opened["intent"], "overview")
            self.assertEqual(opened["model_calls"], 0)
            self.assertFalse(model.requests)

            def followup(question, reply):
                start = len(model.requests)
                model.reply = reply
                out = srv.agent.ask(question=question, session_id=opened["session_id"])
                sent = model.requests[start:]
                self.assertTrue(sent)
                self.assertEqual(out["engine"], "langgraph")
                self.assertTrue(out["context"]["flexible"])
                self.assertEqual(out["projects"], [title])
                self.assertEqual(out["model_calls"], len(sent))
                self.assertEqual(out["tokens"], 23 * len(sent))
                self.assertIn("validate", out["nodes"])
                self.assertIn("verify", out["nodes"])
                for payload in sent:
                    self.assertEqual(payload["文件"], title)
                for citation in out["citations"]:
                    self.assertEqual(citation["project"], title)
                    self.assertEqual(citation["text"], srv.view62.lookup[citation["id"]]["text"])
                return out

            yield followup

    def test_three_obligations_can_share_one_citation(self):
        with self.selected() as ask:

            def model(payload):
                evidence = "".join(payload["资料"]["原文"])
                self.assertIn("研修生个人借用仪器", evidence)
                self.assertIn("带队教师组织集体采集", evidence)
                return ["不超过7天", "不超过2台", "1个工作日"]

            out = ask(QUESTION, model)
            self.assertEqual(out["status"], "answered")
            self.assertEqual(out["model_calls"], 1)
            self.assertEqual(len(out["citations"]), 1)
            self.assertIn("第四条", out["citations"][0]["text"])
            for excerpt in ("不超过7天", "不超过2台", "1个工作日"):
                self.assertIn(excerpt, out["answer"])

    def test_bad_span_and_different_document_do_not_publish(self):
        with self.selected() as ask:
            for proposals in (
                ["不超过9999天", "不超过2台", "1个工作日"],
                ["2600元", "1200元", "900元"],
            ):
                with self.subTest(proposals=proposals):
                    out = ask(QUESTION, lambda _, values=proposals: values)
                    self.assertEqual(out["status"], "invalid")
                    self.assertEqual(out["citations"], [])
                    self.assertNotIn(proposals[0], out["answer"])
                    self.assertIn("reconcile", out["nodes"])
                    self.assertEqual(out["model_calls"], 2)

    def test_table_addresses_resolve_to_three_distinct_cells(self):
        title = "青松试验中心资源规划"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{title}.txt"
            path.write_text(PLANNING, encoding="utf-8")
            with self.selected(title, path) as ask:

                def choose_codes(payload):
                    lines = payload["资料"]["表格"]
                    row = next(line for line in lines if "藏书数量" in line)
                    codes = re.findall(r"([A-Z]\d+) 20\d\d年(?:目标|实际)=", row)
                    self.assertEqual(len(codes), 3)
                    return codes

                out = ask(
                    "附表里藏书数量2024年实际、2025年目标、2026年目标分别是多少？", choose_codes
                )
                self.assertEqual(out["status"], "answered")
                cells = out["citations"]
                self.assertEqual([c["text"] for c in cells], ["400册", "600册", "850册"])
                self.assertEqual(len({c["id"] for c in cells}), 3)
                for heading in ("2024年实际", "2025年目标", "2026年目标"):
                    self.assertIn(heading, out["answer"])


if __name__ == "__main__":
    unittest.main()
