"""Runtime for the original trained checkpoints. No implicit weight downloads."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from .bio import decode, labels_for, viterbi

FORMAT = "zhangheng-char-bert-v1"
LABELS = {
    "structure": ["PAD", *labels_for("structure")[1:], "O"],
    "condition": labels_for("condition"),
    "rank": [],
}
INPUTS = {
    "bert_ner_incremental_12_24weights.h5": "a54455b6c10275542487433f293fd17d6034d0ecad2b99a3bcd130f18ba2498a",
    "vocab.txt": "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c",
    "bert_config.json": "7aaad0335058e2640bcb2c2e9a932b1cd9da200c46ea7b8957d54431f201c015",
    "structure": "79ced51782c798d1395fb26e69ea54ea91b85adf39655371996be77afa83d597",
    "condition": "597cf7556b6c44212d54678324b22b6086cd99f75bc4d899b33b043b4448df2d",
    "rank": "ce4fb076408354109e031dbffcfddd59d2f399a557c744798ead885dde16ef93",
}


def file_digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def check_digest(path, expected):
    if not path.is_file() or file_digest(path) != expected:
        raise ValueError(f"Missing or incompatible model input {path.name}")


def make_head(encoder, task):
    from torch import nn
    from .reranker import make_head as pair_head

    if task == "rank":
        return pair_head(encoder)
    return nn.Linear(encoder.config.hidden_size, len(LABELS[task]))


def make_model(folder, task):
    from torch import nn
    from transformers import BertConfig, BertModel

    cfg = BertConfig.from_json_file(str(folder / "bert_config.json"))
    model = nn.Module()
    model.backbone = BertModel(cfg)
    model.head = make_head(model.backbone, task)
    return model


def _manifest(folder, task):
    record = json.loads((folder / "legacy.json").read_text(encoding="utf-8"))
    if (
        not isinstance(record, dict)
        or task not in LABELS
        or any(
            (
                record.get("format") != FORMAT,
                record.get("task") != task,
                record.get("labels") != LABELS[task],
                record.get("base_sha256") != INPUTS["bert_ner_incremental_12_24weights.h5"],
                record.get("delta_sha256") != INPUTS[task],
            )
        )
    ):
        raise ValueError("wrong legacy BERT task, source or labels")
    for name in ("vocab.txt", "bert_config.json"):
        check_digest(folder / name, INPUTS[name])
    check_digest(folder / "model.safetensors", record.get("sha256"))
    return record


class _Runtime:
    def __init__(self, path, task, device):
        folder = Path(path)
        self.manifest = _manifest(folder, task)
        import torch
        from tokenizers import BertWordPieceTokenizer
        from safetensors.torch import load_file

        self.torch = torch
        self.device = torch.device(
            ("cuda" if torch.cuda.is_available() else "cpu") if device == "auto" else device
        )
        self.task = task
        self.model = make_model(folder, task)
        self.model.load_state_dict(load_file(str(folder / "model.safetensors")), strict=True)
        self.model.requires_grad_(False).eval().to(self.device)
        self.tokenizer = BertWordPieceTokenizer(
            str(folder / "vocab.txt"), lowercase=True, strip_accents=True
        )
        self._ids = {}
        self.stats = {"rows": 0, "windows": 0, "batches": 0}

    def tokens(self, text):
        """Legacy training isolated every non-space Unicode character before WordPiece."""
        ids = []
        positions = []
        for i, c in enumerate(text):
            if c.isspace():
                continue
            if c not in self._ids:
                pieces = self.tokenizer.encode(c, add_special_tokens=False).ids
                self._ids[c] = (
                    pieces[0] if len(pieces) == 1 else self.tokenizer.token_to_id("[UNK]")
                )
            ids.append(self._ids[c])
            positions.append(i)
        return ids, positions

    def _batch(self, rows):
        size = max(map(len, rows))
        self.stats["batches"] += 1
        self.stats["windows"] += len(rows)
        return self.torch.tensor(
            [row + [0] * (size - len(row)) for row in rows], device=self.device
        )

    def close(self):
        self.model = None
        self._ids.clear()


def _structural(tags, probs, locations):
    # Like the trained catalog decoder, resume a broken I-X as a new span.
    start = None
    current = None
    for i, tag in enumerate([*tags, 0]):
        kind = (tag - 1) // 2 if 1 <= tag <= 6 else None
        if current is not None and (kind != current or tag % 2):
            yield (
                ("NUMBER", "TITLE", "PAGE")[current],
                locations[start],
                locations[i - 1] + 1,
                round(sum(probs[start:i]) / (i - start), 5),
            )
            current = None
        if kind is not None and current is None:
            current = kind
            start = i


def _windows(ids):
    start = 0
    while start < len(ids):
        end = min(start + 126, len(ids))
        yield start, end, ids[start:end]
        if end == len(ids):
            break
        start = end - 36


def _excerpt(question, line):
    text = "".join(line.split()).lower() or "。"
    if len(text) <= 112:
        return text

    def grams(t):
        return {t[i : i + 2] for i in range(len(t) - 1)}

    keys = grams(question)
    options = [text[j : j + 112] for j in range(0, len(text) - 111, 48)] + [text[-112:]]
    return max(options, key=lambda t: len(keys & grams(t)))


class LegacyBIO(_Runtime):
    """Structure and condition models use distinct labels, heads and decoding."""

    def __init__(self, path, task, device="auto"):
        if task not in ("structure", "condition"):
            raise ValueError("not a BIO checkpoint")
        super().__init__(path, task, device)

    def _structure(self, texts):
        """The original eight-class head uses per-token softmax, not BIO Viterbi."""
        torch = self.torch
        encoded = [self.tokens(text) for text in texts]
        answer = [[] for _ in encoded]
        order = sorted(
            (i for i, (ids, _) in enumerate(encoded) if ids), key=lambda i: len(encoded[i][0])
        )
        with torch.inference_mode():
            for start in range(0, len(order), 32):
                group = order[start : start + 32]
                tokens = self._batch([[101, *encoded[i][0], 102] for i in group])
                h = self.model.backbone(
                    input_ids=tokens, attention_mask=tokens.ne(0)
                ).last_hidden_state
                probs = self.model.head(h).float().softmax(-1).cpu()
                if not torch.isfinite(probs).all():
                    raise RuntimeError("non-finite structure probabilities")
                for i, p in zip(group, probs, strict=True):
                    loc = encoded[i][1]
                    values, tags = p[1 : len(loc) + 1].max(-1)
                    confidence = [round(v, 5) for v in values.tolist()]
                    answer[i] = list(_structural(tags.tolist(), confidence, loc))
        return answer

    def _predict(self, texts):
        if self.task == "structure":
            return self._structure(texts)
        import numpy as np

        torch = self.torch
        labels = LABELS[self.task]
        positions = []
        scores = []
        weights = []
        slices = []
        for index, text in enumerate(texts):
            ids, loc = self.tokens(text)
            positions.append(loc)
            scores.append(np.zeros((len(ids), len(labels)), dtype=np.float32))
            weights.append(np.zeros(len(ids), dtype=np.float32))
            slices.extend((index, a, b, row) for a, b, row in _windows(ids))
        slices.sort(key=lambda item: len(item[-1]))
        size = 48
        with (
            torch.inference_mode(),
            torch.autocast(self.device.type, enabled=self.device.type == "cuda"),
        ):
            for i in range(0, len(slices), size):
                group = slices[i : i + size]
                tokens = self._batch([[101, *row, 102] for _, _, _, row in group])
                h = self.model.backbone(
                    input_ids=tokens, attention_mask=tokens.ne(0)
                ).last_hidden_state
                logits = self.model.head(h[:, 1:-1, :]).float().cpu().numpy()
                if not np.isfinite(logits).all():
                    raise RuntimeError("non-finite legacy emissions")
                for (owner, a, b, _), vals in zip(group, logits, strict=True):
                    offset = np.arange(b - a)
                    weight = np.minimum(np.minimum(offset + 1, b - a - offset), 19)
                    scores[owner][a:b] += vals[: b - a] * weight[:, None]
                    weights[owner][a:b] += weight
        answer = []
        for loc, raw, counts in zip(positions, scores, weights, strict=True):
            if not loc:
                answer.append([])
                continue
            if not (counts > 0).all():
                raise RuntimeError("missing emission window")
            logits = raw / counts[:, None]
            tags = viterbi(logits, labels)
            answer.append(decode([(i, i + 1) for i in loc], tags, labels))
        return answer

    def annotate(self, rows):
        key = "bio" if self.task == "structure" else "ner"
        for i in range(0, len(rows), 2048):
            groups = {}
            for row in rows[i : i + 2048]:
                row[key] = []
                text = row["text"]
                if key == "bio":
                    if row.get("cell") or not (
                        len(text) <= 112
                        or any(row.get(k) for k in ("toc", "outline", "number", "bold"))
                        or re.match(r"^第.{1,9}[章节编条]", text)
                    ):
                        continue
                    text = text[:115]
                groups.setdefault(text, []).append(row)
            self.stats["rows"] += sum(map(len, groups.values()))
            for targets, values in zip(groups.values(), self._predict(groups), strict=True):
                # decode() returns training offsets first. The document index, like
                # LocalBIO, stores label-first tuples for citation and assignment.
                if key == "ner":
                    values = [(label, a, b) for a, b, label in values]
                for row in targets:
                    row[key] = values.copy()


class LegacyReranker(_Runtime):
    """Trained question-passage scores with the original retrieval-order prior."""

    def __init__(self, path, device="auto"):
        super().__init__(path, "rank", device)

    def score(self, q, texts):
        from .reranker import logits

        torch = self.torch
        if (
            not isinstance(q, str)
            or not q.strip()
            or len(q) > 4096
            or not isinstance(texts, list)
            or not all(isinstance(t, str) and len(t) <= 100000 for t in texts)
        ):
            raise ValueError("Invalid query or passages")
        clean = re.sub(r"\s+", "", re.sub("《[^》]{2,120}》", "", q)).lower()[:76] or "？"
        query = [101, *self.tokens(clean)[0], 102]
        self.stats["rows"] += len(texts)
        out = []
        with (
            torch.inference_mode(),
            torch.autocast(self.device.type, enabled=self.device.type == "cuda"),
        ):
            for offset in range(0, len(texts), 20):
                ids = self._batch(
                    [
                        [*query, *self.tokens(_excerpt(clean, t))[0], 102]
                        for t in texts[offset : offset + 20]
                    ]
                )
                index = torch.arange(ids.shape[1], device=self.device)[None, :]
                valid = ids.ne(0)
                segment = (index >= len(query)) & valid
                qmask = (index > 0) & (index < len(query) - 1)
                dmask = segment & ids.ne(102)
                values = logits(
                    self.model.backbone, self.model.head, (ids, valid, segment.long(), qmask, dmask)
                )
                out.extend(values.cpu().tolist())
        if not all(map(math.isfinite, out)):
            raise RuntimeError("non-finite reranker score")
        return out

    def rank(self, q, texts):
        import numpy as np

        if not texts:
            return []
        z = np.asarray(self.score(q, texts), dtype=np.float32)
        prior = -np.log(np.arange(1, len(z) + 1))
        fused = prior + 0.5 * (z - z.mean()) / max(z.std(), 1e-5)
        return np.argsort(-fused, kind="stable").tolist()


def bio_model(path, task, default):
    if (Path(path) / "legacy.json").is_file():
        return LegacyBIO(path, task)
    return default(path, task)


def reranker_model(path, default):
    if (Path(path) / "legacy.json").is_file():
        return LegacyReranker(path)
    return default(path)
