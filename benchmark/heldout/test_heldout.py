"""Tests on invented data. Neither a network connection nor an agent is required."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from . import generate, score
from . import restore_cases as restore


class TestEvidenceScoring(unittest.TestCase):
    def setUp(self):
        self.doc = dict(
            id=1,
            project="校样甲",
            text="示例行 甲组15元，乙组5元，丙组一百元。",
            source="demo",
            locator="行1",
            version=1,
        )
        self.catalog = [{"title": "校样", "project": "校样甲", "raw_sha256": "hash"}]
        self.corpus = score.Corpus(self.catalog, [self.doc])
        self.case = {
            "id": "t1",
            "session": "session1",
            "turn": 1,
            "kind": "triple",
            "tags": [],
            "project": "校样",
            "sha256": "hash",
            "question": "丙、甲、乙分别多少？",
            "facts": [
                {"row": score.digest(self.doc["text"]), "value": v}
                for v in ("一百元", "15元", "5元")
            ],
        }

    def item(self, values=("一百元", "15元", "5元")):
        return {
            "id": "t1",
            "wall_ms": 15,
            "error": "",
            "run": {
                "status": "answered",
                "question": self.case["question"],
                "answer": "\n\n".join(f"提问 → {v} [1]" for v in values),
                "context": {"project": "校样甲"},
                "citations": [dict(self.doc, n=1)],
                "ranking": [[2, 1]],
                "tokens": 15,
                "model_calls": 1,
            },
        }

    def grade(self, item):
        return score.score_one(self.case, item, self.corpus)

    def test_reusing_same_source_is_fine_if_binding_is_correct(self):
        row = self.grade(self.item())
        self.assertTrue(row["ok"])
        self.assertEqual((row["rr"], row["point_hits"]), (0.5, 3))
        self.assertIsNone(row["all_values_in_prompt"])

    def test_wrong_order_is_not_a_win_even_on_same_row(self):
        row = self.grade(self.item(("一百元", "5元", "15元")))
        self.assertFalse(row["ok"])
        self.assertEqual(row["point_hits"], 1)

    def test_dumping_paragraph_does_not_prove_three_bindings(self):
        row = self.grade(self.item([self.doc["text"]] * 3))
        self.assertFalse(row["ok"])
        self.assertEqual(row["point_hits"], 0)

    def test_question_echo_does_not_count(self):
        item = self.item(("甲组", "乙组", "丙组"))
        item["run"]["answer"] = item["run"]["answer"].replace("提问", "一百元 15元 5元")
        self.assertEqual(self.grade(item)["point_hits"], 0)

    def test_wrong_citation_or_coordinate_fails(self):
        for field, value in [
            ("project", "校样乙"),
            ("version", 2),
            ("locator", "行8"),
            ("text", "改写"),
        ]:
            with self.subTest(field=field):
                item = self.item()
                item["run"]["citations"][0][field] = value
                self.assertFalse(self.grade(item)["ok"])

    def test_invented_or_unattributed_value_fails(self):
        for answer in (
            "一百元 [1]\n15元 [1]\n5元",
            "一百元 [1]\n15元 [1]\n5元 [2]",
            "一百元 [1]\n15元 [1]\n有5元 [1]",
        ):
            item = self.item()
            item["run"]["answer"] = answer
            self.assertFalse(self.grade(item)["ok"])

    def test_containment_is_numeric(self):
        for text, value in [
            ("15元", "5元"),
            ("一百元", "百元"),
            ("0.5%", "5%"),
            ("三十天", "十天"),
        ]:
            self.assertFalse(score.has(text, value))
        self.assertTrue(score.has("金额为 ５ 元", "5元"))

    def test_snapshot_and_uniqueness_checks(self):
        with self.assertRaises(ValueError):
            self.corpus.addresses(dict(self.case, sha256="changed"))
        with self.assertRaises(ValueError):
            score.Corpus(self.catalog, [self.doc, dict(self.doc, id=2)]).addresses(self.case)
        with self.assertRaises(ValueError):
            score.keyed([self.case, self.case])

    def test_retrieval_is_not_prompt_exposure(self):
        item = self.item()
        item["shown"] = [json.dumps({"sources": ["仅15元。"]})]
        result = self.grade(item)
        self.assertTrue(result["retrieved_all_at_5"])
        self.assertFalse(result["all_values_in_prompt"])
        item["shown"] = [json.dumps({"sources": [self.doc["text"]]})]
        self.assertTrue(self.grade(item)["all_values_in_prompt"])

    def test_pairing_counts_session_as_unit(self):
        old = [{"id": i, "ok": False, "session": i // 3} for i in range(6)]
        new = [dict(item, ok=True) for item in old]
        result = score.paired(old, new, n=100)
        self.assertEqual(result["gain"], 6)
        self.assertEqual(result["sessions"], 2)
        self.assertEqual(result["paired_ci95_pp"], [100.0, 100.0])
        with self.assertRaises(ValueError):
            score.paired(old, new[::-1])

    def test_failure_is_not_dropped(self):
        failure = self.grade({"id": "t1", "run": None, "wall_ms": 100, "error": "TimeoutError"})
        report = score.summarize([self.grade(self.item()), failure])
        self.assertEqual((report["n"], report["passed"], report["missing_costs"]), (2, 1, 1))

    def test_generator_reproducible_and_bound_to_raw_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            items = []
            for name in ("校样甲", "校样乙"):
                lines = [
                    f"第{n}条 本条系虚构的示例文字，仅限单元测试使用。" for n in ("一", "二", "三")
                ]
                lines.append("第四条 甲组15元，乙组5元，丙组一百元。")
                (root / (name + ".txt")).write_text("\n".join(lines), encoding="utf8")
                items.append(
                    dict(
                        title=name,
                        article="第四条",
                        question="列出三个金额分别是多少",
                        values=["15元", "5元", "一百元"],
                        row=score.digest(lines[-1]),
                    )
                )
            first = generate.generate(root, items, count=1)
            self.assertEqual(first, generate.generate(root, items, count=1))
            chosen = next(q for q in first if q["kind"] == "triple")
            target = root / (chosen["project"] + ".txt")
            self.assertEqual(chosen["sha256"], hashlib.sha256(target.read_bytes()).hexdigest())
            items[0]["question"] = "不慎把15元抄进问题"
            with self.assertRaises(ValueError):
                generate.generate(root, items, count=1)


class TestPublishedCoordinates(unittest.TestCase):
    def test_frozen_coordinate_integrity(self):
        path = restore.HERE / "prompts.jsonl"
        restore.verify(path.read_bytes(), restore.PROMPT_SHA, path.name)
        restore.verify((restore.HERE / "score.py").read_bytes(), restore.SCORER_SHA, "scorer")
        templates = list(score.read_jsonl(path))
        self.assertEqual(len(score.keyed(templates)), 870)
        self.assertEqual(sum(len(t["spans"]) for t in templates), 954)
        self.assertEqual(len({t["session"] for t in templates}), 24)
        for template in templates:
            self.assertEqual(
                set(template),
                {"id", "session", "turn", "question", "kind", "tags", "doc", "sha256", "spans"},
            )
            self.assertTrue(
                all(
                    len(span) == 3 and all(isinstance(i, int) for i in span)
                    for span in template["spans"]
                )
            )

    def test_unicode_offsets_and_hashes(self):
        docs = {"D": ("校样", "hash", ["第一条 😀 甲组5元。"])}
        item = dict(
            id="test",
            session="s",
            turn=1,
            question="多少",
            kind="fact",
            tags=[],
            doc="D",
            sha256="hash",
            spans=[[1, 8, 10]],
        )
        self.assertEqual(restore.reconstruct(item, docs)["facts"][0]["value"], "5元")
        with self.assertRaises(ValueError):
            restore.reconstruct(dict(item, sha256="changed"), docs)
        for span in ([1, -1, 10], [0, 8, 10], [1, 8, 22], [1, 8, 8]):
            with self.assertRaises(ValueError):
                restore.reconstruct(dict(item, spans=[span]), docs)

    def test_article_uses_normalized_text(self):
        docs = {"D": ("校样", "hash", ["第一条 文字 ５ 字。"])}
        item = dict(
            id="test",
            session="s",
            turn=1,
            question="原文",
            kind="article",
            tags=[],
            doc="D",
            sha256="hash",
            spans=[[1, 4, 11]],
        )
        result = restore.reconstruct(item, docs)
        self.assertEqual(result["facts"][0]["value"], "文字5字。")

    def test_digest_mismatch_fails_closed(self):
        with self.assertRaises(ValueError):
            restore.verify(b"changed", restore.QUESTION_SHA, "example")


if __name__ == "__main__":
    unittest.main()
