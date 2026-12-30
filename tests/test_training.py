"""Runs offline. A tiny randomly initialized BERT checks all three training paths."""

import gc
import importlib.util
import io
import json
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path

from training.bio import decode, encode, labels_for, span_metrics, viterbi
from training.data import examples, validate
from training.reranker import LocalReranker, order, rank_metrics
from training.train import train


class LabelTests(unittest.TestCase):
    def test_offsets_ignore_special_tokens_but_keep_spaces(self):
        text = "一　标题 10"
        offsets = [(0, 0), (0, 1), (2, 3), (3, 4), (5, 7), (0, 0)]
        spans = [(0, 1, "NUMBER"), (2, 4, "TITLE"), (5, 7, "PAGE")]
        y = encode(text, offsets, spans, "structure")
        self.assertEqual(y, [-100, 1, 3, 4, 5, -100])
        self.assertEqual(decode(offsets[1:-1], y[1:-1], labels_for("structure")), spans)

    def test_no_lossy_alignment(self):
        for spans in (
            [[0, 1, "PAGE"]],
            [[-1, 1, "TITLE"]],
            [[0, 2, "MONEY"]],
            [[0, 2, "NUMBER"], [0, 2, "TITLE"]],
        ):
            with self.subTest(spans=spans), self.assertRaises(ValueError):
                encode("25", [(0, 2)], spans, "structure")

    def test_decoder_requires_matching_predecessor(self):
        emissions = [[10, 4, 1, 50, 30], [1, 2, 1, 42, 0]]
        labels = ["O", "B-PAGE", "B-TITLE", "I-PAGE", "I-TITLE"]
        self.assertEqual(viterbi(emissions, labels), [1, 3])
        with self.assertRaises(ValueError):
            viterbi([[float("nan")]], ["O"])

    def test_exact_entity_f1(self):
        metrics = span_metrics(
            [[(0, 1, "PAGE"), (2, 5, "TITLE")]], [[(0, 1, "PAGE"), (2, 4, "TITLE")]]
        )
        self.assertEqual(metrics["f1"], 0.5)
        self.assertEqual(metrics["exact"], 0.0)

    def test_examples_and_split_guards(self):
        for task in ("structure", "condition", "rank"):
            data = validate(examples(task), task)
            data["train"][0]["doc"] = data["test"][0]["doc"]
            with self.assertRaises(ValueError):
                validate(data, task)
        data = examples("rank")
        data["dev"][0]["query"] = "  " + data["test"][0]["query"]
        with self.assertRaises(ValueError):
            validate(data, "rank")

    def test_pairwise_order_and_metrics(self):
        self.assertEqual(order([0.1, 1, 1]), [1, 2, 0])
        rows = examples("rank")["dev"]
        self.assertEqual(rank_metrics(rows, [[2, 1]])["mrr"], 0.5)
        self.assertEqual(rank_metrics(rows, [[1, 2]])["ndcg@5"], 1)
        rows[0]["candidates"][0]["label"] = 1
        with self.assertRaises(ValueError):
            validate({**examples("rank"), "dev": rows}, "rank")


@unittest.skipUnless(
    all(importlib.util.find_spec(x) for x in ("torch", "transformers", "safetensors")),
    "optional training dependencies not installed",
)
class ModelRoundtripTests(unittest.TestCase):
    def test_train_reload_predict(self):
        import torch
        from transformers import (
            AutoModelForTokenClassification,
            BertConfig,
            BertModel,
            BertTokenizerFast,
        )

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "base"
            base.mkdir()
            words = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]", "10"]
            words.extend(
                sorted(
                    set(
                        "".join(
                            json.dumps(examples(t), ensure_ascii=False)
                            for t in ("structure", "condition", "rank")
                        )
                    )
                )
            )
            (base / "vocab.txt").write_text(
                "\n".join(x for x in words if x.strip()) + "\n", encoding="utf-8"
            )
            tok = BertTokenizerFast(vocab_file=str(base / "vocab.txt"))
            tok.save_pretrained(base)
            cfg = BertConfig(
                vocab_size=len(tok),
                hidden_size=12,
                num_attention_heads=2,
                num_hidden_layers=3,
                intermediate_size=24,
                max_position_embeddings=64,
            )
            torch.manual_seed(8)
            BertModel(cfg, add_pooling_layer=False).save_pretrained(base, safe_serialization=True)
            for task in ("structure", "condition", "rank"):
                output = Path(tmp) / task
                args = Namespace(
                    base=base,
                    task=task,
                    output=output,
                    data=None,
                    device="cpu",
                    batch_size=2,
                    epochs=1,
                    max_length=64,
                )
                with redirect_stdout(io.StringIO()):
                    stats = train(args)
                self.assertTrue(stats["fixture_only"])
                self.assertEqual(stats["selected_epoch"], 1)
                self.assertTrue((output / "training.json").exists())
                self.assertTrue((output / "model.safetensors").exists())
                with self.assertRaises(FileExistsError):
                    train(args)
                if task == "rank":
                    with LocalReranker(output) as model:
                        self.assertEqual(model.rank("办理期限", []), [])
                        ranked = model.rank("办理期限", ["补助金", "三日内", "五元"])
                        self.assertEqual(sorted(ranked), [0, 1, 2])
                    self.assertIn("mrr", stats["test"])
                else:
                    model = AutoModelForTokenClassification.from_pretrained(
                        output, local_files_only=True, use_safetensors=True
                    )
                    self.assertEqual(list(model.config.id2label.values()), labels_for(task))
                    self.assertIn("f1", stats["test"])
                del model
                gc.collect()


if __name__ == "__main__":
    unittest.main()
