"""Legacy conversion checks run without optional ML dependencies or private files."""

import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from training.convert import BASE_WEIGHTS, h5_key
from training.legacy import (
    FORMAT,
    INPUTS,
    LABELS,
    LegacyBIO,
    LegacyReranker,
    _excerpt,
    _manifest,
    _structural,
    _windows,
    bio_model,
    file_digest,
    reranker_model,
)


class LegacyContractTests(unittest.TestCase):
    def test_h5_names_match_keras_export(self):
        prefix = "tf_bert_model/tf_bert_model/bert/"
        for name, suffix in (
            ("encoder.layer.11.output.dense.weight", "encoder/layer_._11/output/dense/kernel"),
            ("encoder.layer.0.output.LayerNorm.bias", "encoder/layer_._0/output/LayerNorm/beta"),
            ("embeddings.word_embeddings.weight", "embeddings/word_embeddings/weight"),
            (
                "embeddings.token_type_embeddings.weight",
                "embeddings/token_type_embeddings/embeddings",
            ),
        ):
            self.assertEqual(h5_key("backbone." + name), prefix + suffix + ":0")
        self.assertEqual(h5_key("head.weight"), "dense/catalog_extractor/dense/kernel:0")
        with self.assertRaises(ValueError):
            h5_key("wrong.weight")

    def test_three_distinct_heads(self):
        self.assertEqual(
            LABELS["structure"],
            ["PAD", "B-NUMBER", "I-NUMBER", "B-TITLE", "I-TITLE", "B-PAGE", "I-PAGE", "O"],
        )
        self.assertEqual(LABELS["condition"][0], "O")
        self.assertEqual(len(LABELS["condition"]), 11)
        self.assertEqual(LABELS["rank"], [])
        self.assertEqual(len({INPUTS[k] for k in LABELS}), 3)

    def test_wrong_source_task_labels_and_corrupted_output_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            manifest = folder / "legacy.json"
            for name in ("vocab.txt", "bert_config.json", "model.safetensors"):
                (folder / name).write_bytes(name.encode())
            record = dict(
                format=FORMAT,
                task="structure",
                labels=LABELS["structure"],
                base_sha256=INPUTS[BASE_WEIGHTS],
                delta_sha256=INPUTS["structure"],
                sha256=file_digest(folder / "model.safetensors"),
            )
            with patch.dict(
                INPUTS, {n: file_digest(folder / n) for n in ("vocab.txt", "bert_config.json")}
            ):
                manifest.write_text(json.dumps(record), encoding="utf-8")
                self.assertEqual(_manifest(folder, "structure"), record)
                with self.assertRaises(ValueError):
                    _manifest(folder, "rank")
                for field, value in (
                    ("labels", LABELS["condition"]),
                    ("delta_sha256", INPUTS["rank"]),
                    ("base_sha256", ""),
                    ("format", "unknown"),
                ):
                    manifest.write_text(json.dumps({**record, field: value}), encoding="utf-8")
                    with self.subTest(field=field), self.assertRaises(ValueError):
                        _manifest(folder, "structure")
                manifest.write_text(json.dumps(record), encoding="utf-8")
                (folder / "model.safetensors").write_bytes(b"bad")
                with self.assertRaises(ValueError):
                    _manifest(folder, "structure")

    def test_dispatch_is_explicit_and_never_falls_back_silently(self):
        default = Mock()
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIs(bio_model(folder, "structure", default), default.return_value)
            default.assert_called_once_with(folder, "structure")
            default.reset_mock()
            self.assertIs(reranker_model(folder, default), default.return_value)
            default.assert_called_once_with(folder)
            default.reset_mock()
            (folder / "legacy.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                bio_model(folder, "condition", default)
            with self.assertRaises(ValueError):
                reranker_model(folder, default)
            default.assert_not_called()

    def test_isolated_unicode_offsets_unknowns_and_cache(self):
        model = LegacyBIO.__new__(LegacyBIO)
        model._ids = {}
        model.tokenizer = Mock()
        model.tokenizer.encode.side_effect = [Mock(ids=[4]), Mock(ids=[7, 8]), Mock(ids=[])]
        model.tokenizer.token_to_id.return_value = 100
        self.assertEqual(model.tokens("二　㊣ 二 🖊"), ([4, 100, 4, 100], [0, 2, 4, 6]))
        self.assertEqual(model.tokenizer.encode.call_count, 3)

    def test_structure_spans_include_whitespace_and_recover_invalid_i(self):
        tags = [1, 2, 7, 4, 4, 5, 5, 0]
        self.assertEqual(
            list(_structural(tags, [0.5] * 8, [0, 2, 3, 4, 5, 6, 7, 8])),
            [("NUMBER", 0, 3, 0.5), ("TITLE", 4, 6, 0.5), ("PAGE", 6, 7, 0.5), ("PAGE", 7, 8, 0.5)],
        )

    def test_condition_windows_cover_every_character(self):
        for length in (0, 1, 126, 127, 217, 1025):
            windows = list(_windows(list(range(length))))
            self.assertEqual({x for _, _, row in windows for x in row}, set(range(length)))
            for i, (a, b, row) in enumerate(windows):
                self.assertLessEqual(len(row), 126)
                self.assertEqual(row, list(range(a, b)))
                if i:
                    self.assertEqual(windows[i - 1][1] - a, 36)

    def test_index_contract_keeps_label_before_offsets(self):
        model = LegacyBIO.__new__(LegacyBIO)
        model.task = "condition"
        model.stats = {"rows": 0}
        model._predict = Mock(return_value=[[(1, 4, "MONEY")]])
        rows = [dict(text="共50元"), dict(text="共50元")]
        model.annotate(rows)
        self.assertIsNot(rows[0]["ner"], rows[1]["ner"])
        for row in rows:
            kind, start, end = row["ner"][0]
            self.assertEqual((kind, row["text"][start:end]), ("MONEY", "50元"))

    def test_rank_excerpt_uses_query_overlap_and_tail(self):
        text = "甲" * 250 + "最长办理时限"
        excerpt = _excerpt("最长办理时限是多少", text)
        self.assertEqual(len(excerpt), 112)
        self.assertTrue(excerpt.endswith("最长办理时限"))
        self.assertEqual(_excerpt("查询", " A   2 "), "a2")
        self.assertEqual(_excerpt("查询", " "), "。")


MODELS = os.environ.get("ZHANGHENG_MIGRATED_MODELS")


@unittest.skipUnless(MODELS, "Optional private checkpoint smoke test")
class MigratedModelTests(unittest.TestCase):
    def test_three_real_models(self):
        folder = Path(MODELS)
        rows = [
            dict(text=t)
            for t in (
                "第二章 重点项目",
                "第四条 申请人应在受理之日起30日内提交补充资料。",
                "属于特殊情况的，补贴最高不超过5000元。",
                "项目管理与申报工作。" * 30 + "其他情况除外。",
            )
        ]
        for task, key, count in (("structure", "bio", 18), ("condition", "ner", 34)):
            model = LegacyBIO(folder / task, task)
            model.annotate(rows)
            self.assertEqual(model.manifest["trained_tensors"], count)
            self.assertEqual(len(model.model.state_dict()), 201)
            self.assertGreater(model.stats["batches"], 0)
            self.assertTrue(any(row[key] for row in rows))
            model.close()
        self.assertIn(("TITLE", 4, 8), [span[:3] for span in rows[0]["bio"]])
        self.assertIn(("TIME", 14, 17), rows[1]["ner"])
        self.assertIn(("MONEY", 15, 20), rows[2]["ner"])
        rank = LegacyReranker(folder / "rank")
        self.assertEqual(len(rank.model.state_dict()), 203)
        self.assertEqual(rank.manifest["trained_tensors"], 20)
        q = "补贴金额多少？"
        texts = [x["text"] for x in rows]
        self.assertTrue(all(map(math.isfinite, rank.score(q, texts))))
        order = rank.rank(q, texts)
        self.assertEqual(sorted(order), list(range(len(rows))))
        self.assertEqual(order[0], 2)
        rank.close()
