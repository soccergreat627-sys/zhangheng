"""Offline question/passage cross-encoder. Importing this module does not load torch."""

import json
import math
from pathlib import Path

FORMAT = "zhangheng-bert-pair-v1"


def open_backbone(folder):
    """Only load an existing BERT directory, never a model ID, pickle or remote code."""
    from transformers import BertModel, BertTokenizerFast

    folder = Path(folder).resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("expected a local BERT folder")
    tokenizer = BertTokenizerFast.from_pretrained(folder, local_files_only=True)
    backbone, info = BertModel.from_pretrained(
        folder,
        local_files_only=True,
        use_safetensors=True,
        add_pooling_layer=False,
        output_loading_info=True,
    )
    if backbone.config.model_type != "bert" or info["missing_keys"] or info["mismatched_keys"]:
        raise ValueError("checkpoint must include a complete BERT encoder")
    if len(tokenizer) != backbone.config.vocab_size or tokenizer.pad_token_id is None:
        raise ValueError("tokenizer and BERT vocabulary disagree")
    return tokenizer, backbone


def make_head(backbone):
    from torch import nn

    width = backbone.config.hidden_size * 5
    return nn.Sequential(nn.LayerNorm(width), nn.Dropout(0.1), nn.Linear(width, 1))


def paired_batch(tokenizer, query, texts, limit, device):
    """Preserve the first question tokens even if the candidate is very long."""
    import torch

    cap = min(76, (limit - 3) // 2)
    query_ids = tokenizer.encode(query, add_special_tokens=False, truncation=True, max_length=cap)
    if not query_ids:
        raise ValueError("question produced no tokens")
    remaining = limit - 3 - len(query_ids)
    candidates = tokenizer(texts, add_special_tokens=False, truncation=True, max_length=remaining)[
        "input_ids"
    ]
    rows = [tokenizer.build_inputs_with_special_tokens(query_ids, row) for row in candidates]
    size = max(map(len, rows))
    ids = torch.full((len(rows), size), tokenizer.pad_token_id, device=device, dtype=torch.long)
    for i, row in enumerate(rows):
        ids[i, : len(row)] = torch.as_tensor(row, device=device)
    positions = torch.arange(size, device=device)[None, :]
    lengths = torch.tensor(list(map(len, rows)), device=device)[:, None]
    valid = positions < lengths
    doc = (positions >= len(query_ids) + 2) & valid
    qmask = (positions > 0) & (positions <= len(query_ids))
    dmask = doc & (positions < lengths - 1)
    return ids, valid, doc.long(), qmask, dmask


def logits(backbone, head, batch):
    import torch

    ids, valid, segment, qmask, dmask = batch
    h = backbone(input_ids=ids, attention_mask=valid, token_type_ids=segment).last_hidden_state

    def pool(mask):
        return (h * mask[..., None]).sum(1) / mask.sum(1).clamp_min(1)[:, None]

    q, d = pool(qmask), pool(dmask)
    features = torch.cat([h[:, 0], q, d, (q - d).abs(), q * d], dim=1)
    return head(features).flatten().float()


def order(scores):
    if not all(map(math.isfinite, scores)):
        raise ValueError("non-finite ranker score")
    return sorted(range(len(scores)), key=scores.__getitem__, reverse=True)


def rank_metrics(groups, scores):
    """MRR, hit rate, positive-document recall and binary nDCG for fixed pools."""
    total = {"mrr": 0.0, "hit@1": 0.0, "recall@5": 0.0, "ndcg@5": 0.0}
    for group, raw in zip(groups, scores, strict=True):
        if len(raw) != len(group["candidates"]):
            raise ValueError("incomplete ranking")
        hits = [group["candidates"][i]["label"] for i in order(raw)]
        total["mrr"] += 1 / (hits.index(1) + 1)
        total["hit@1"] += hits[0]
        total["recall@5"] += sum(hits[:5]) / sum(hits)
        ideal = sum(1 / math.log2(i + 2) for i in range(min(5, sum(hits))))
        total["ndcg@5"] += sum(x / math.log2(i + 2) for i, x in enumerate(hits[:5])) / ideal
    return {k: v / len(groups) for k, v in total.items()}


class LocalReranker:
    def __init__(self, folder, device="cpu"):
        import torch
        from safetensors.torch import load_file

        folder = Path(folder).resolve(strict=True)
        spec = json.loads((folder / "ranker.json").read_text(encoding="utf-8"))
        self.device = torch.device(device)
        self.tokenizer, self.backbone = open_backbone(folder)
        self.limit = spec["max_length"]
        if (
            spec["format"] != FORMAT
            or type(self.limit) is not int
            or not 8 <= self.limit <= self.backbone.config.max_position_embeddings
        ):
            raise ValueError("incompatible ranker")
        self.head = make_head(self.backbone)
        self.head.load_state_dict(load_file(str(folder / "rank_head.safetensors")), strict=True)
        for model in (self.backbone, self.head):
            model.requires_grad_(False).eval().to(self.device)

    def score(self, q, texts):
        import torch

        if self.backbone is None:
            raise RuntimeError("ranker is closed")
        if not isinstance(q, str) or not q.strip() or len(q) > 4096:
            raise ValueError("expected a non-empty question of at most 4096 characters")
        if not isinstance(texts, list) or not all(isinstance(s, str) for s in texts):
            raise ValueError("expected a list of candidate passages")
        out = []
        with torch.inference_mode():
            for start in range(0, len(texts), 16):
                batch = paired_batch(
                    self.tokenizer, q, texts[start : start + 16], self.limit, self.device
                )
                out.extend(logits(self.backbone, self.head, batch).cpu().tolist())
        if not all(map(math.isfinite, out)):
            raise ValueError("non-finite ranker score")
        return out

    def rank(self, q, texts):
        return order(self.score(q, texts))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        # Drop CPU mmap handles as well as GPU tensors, including on Windows.
        self.backbone = self.head = self.tokenizer = None
