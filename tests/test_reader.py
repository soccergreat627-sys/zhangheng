"""Simulated requests only. Replace HTTPSConnection before creating any reader."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ENGINE = str(Path(__file__).resolve().parents[1] / "engine")
if ENGINE not in sys.path:
    sys.path.insert(0, ENGINE)

from reader67 import Live, Offline, Protocol
from settings_zh import GLMError, MODEL
import transport511 as transport


def receipt(content='{"a":["五日"]}', used=17, model=MODEL, reason="stop"):
    return json.dumps(
        {
            "model": model,
            "usage": {"total_tokens": used},
            "choices": [{"finish_reason": reason, "message": {"content": content}}],
        },
        ensure_ascii=False,
    ).encode()


class ReaderTests(unittest.TestCase):
    def setUp(self):
        fake = patch.object(transport, "HTTPSConnection")
        self.connect = fake.start()
        self.addCleanup(fake.stop)
        self.socket = self.connect.return_value
        self.reply = self.socket.getresponse.return_value
        self.reply.status = 200
        self.reply.length = None
        self.reply.will_close = False
        self.reply.read.return_value = receipt()
        self.fake_key = "simulated-only"
        self.reader = Live(self.fake_key)
        self.addCleanup(self.reader.close)
        self.notes = {"资料": {"原文": ["借期为五日。"]}}

    def ask(self, stage="extract"):
        return self.reader.transact(stage, "借期多久？", self.notes)

    def test_offline_and_invalid_keys_do_not_connect(self):
        with self.assertRaisesRegex(GLMError, "--online"):
            Offline().transact("ground", "问", {})
        for key in ("", "bad\nfield", "bad key", None, "x" * 2049):
            with self.assertRaises(GLMError):
                Live(key)
        with self.assertRaises(GLMError):
            self.ask("unknown")
        with self.assertRaises(GLMError):
            self.reader.transact("ground", self.fake_key, {})
        self.connect.assert_not_called()

    def test_fixed_endpoint_formats_and_contact_filter(self):
        self.assertIsInstance(self.reader, Protocol)
        self.assertIsNone(self.reader.ranker)
        self.notes["资料"]["原文"] += [
            "联系人：小周",
            "邮箱：test@example.org",
            "账号 123456789012",
        ]
        self.notes["前问"] = "api_key=placeholder"
        self.assertEqual(self.ask(), (["五日"], 17))
        self.connect.assert_called_once_with("open.bigmodel.cn", timeout=45)
        args, named = self.socket.request.call_args
        self.assertEqual(args[:2], ("POST", "/api/paas/v4/chat/completions"))
        self.assertEqual(named["headers"]["Authorization"], "Bearer " + self.fake_key)
        body = json.loads(args[2])
        self.assertEqual(body["model"], "glm-4-flashx-250414")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertIs(body["stream"], False)
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(body["max_tokens"], 204)
        outgoing = body["messages"][1]["content"]
        self.assertEqual(json.loads(outgoing)["本轮问题"], "借期多久？")
        for item in ("小周", "test@example.org", "123456789012", "placeholder", self.fake_key):
            self.assertNotIn(item, outgoing)
        self.assertIn("联系人：小周", self.notes["资料"]["原文"])

    def test_table_and_legacy_protocols(self):
        for stage in ("joint", "ground"):
            self.assertEqual(self.ask(stage), (["五日"], 17))
        self.reply.read.return_value = receipt('{"答案":{"a":["A2","B3"]}}')
        self.assertEqual(self.ask("matrix"), (["A2", "B3"], 17))
        self.reply.read.return_value = receipt('{"2":null,"1":3}')
        self.notes["任务"] = [["1", "甲"], ["2", "乙"]]
        for stage in ("read", "repair"):
            self.assertEqual(self.ask(stage), (["3", None], 17))
        self.connect.assert_called_once()

    def test_invalid_receipts_fail_closed(self):
        for response in (
            b"{}",
            b"not json",
            receipt(used=True),
            receipt(used=-1),
            receipt(model="other"),
            b'{"model":"duplicate",' + receipt()[1:],
        ):
            self.reply.read.return_value = response
            with self.assertRaises(GLMError):
                self.ask()

    def test_account_for_invalid_answers_separately_from_refusal(self):
        for content in (
            '{"a":["first"],"a":["second"]}',
            '{"a":[true]}',
            '{"a":[""]}',
            '{"a":[1e999]}',
            '{"a":[NaN]}',
            '{"a":[{}]}',
            r'{"a":["\ud800"]}',
            "not json",
        ):
            self.reply.read.return_value = receipt(content)
            self.assertEqual(self.ask(), (None, 17))
        self.reply.read.return_value = receipt(reason="length")
        self.assertEqual(self.ask(), (None, 17))
        self.reply.read.return_value = receipt('{"a":[]}')
        self.assertEqual(self.ask(), ([], 17))

    def test_http_errors_no_redirects_retries_or_key_disclosure(self):
        for status in (302, 401, 429, 500):
            self.reply.status = status
            with self.assertRaisesRegex(GLMError, str(status)):
                self.ask()
        self.socket.request.side_effect = TimeoutError(self.fake_key)
        with self.assertRaises(GLMError) as caught:
            self.ask()
        self.assertNotIn(self.fake_key, str(caught.exception))
        self.assertEqual(self.socket.request.call_count, 5)
        self.assertEqual(self.socket.close.call_count, 5)

    def test_transport_limits_and_incomplete_reads(self):
        for invalid in (b"x" * (transport.MAX_REQUEST + 1), b'{"model":"other"}'):
            with self.assertRaises(GLMError):
                self.reader.transport.send(invalid)
        self.connect.assert_not_called()
        self.reply.length = transport.MAX_RESPONSE + 1
        with self.assertRaises(GLMError):
            self.ask()
        self.reply.read.assert_not_called()
        self.reply.length = len(receipt()) + 1
        with self.assertRaises(GLMError):
            self.ask()
        self.reply.length = None
        self.reply.read.return_value = b"x" * (transport.MAX_RESPONSE + 1)
        with self.assertRaises(GLMError):
            self.ask()
        self.reply.read.assert_called_with(transport.MAX_RESPONSE + 1)

    def test_reject_overlapping_calls_and_release_after_completion(self):
        def answer(_):
            with self.assertRaisesRegex(GLMError, "上一条"):
                self.ask()
            return receipt()

        self.reply.read.side_effect = answer
        self.assertEqual(self.ask(), (["五日"], 17))
        self.reply.read.side_effect = None
        self.assertEqual(self.ask(), (["五日"], 17))
        self.assertEqual(self.socket.request.call_count, 2)


if __name__ == "__main__":
    unittest.main()
