"Opt-in CPU retrieval. No imports of optional packages or network I/O at import."

from __future__ import annotations

import hashlib
from itertools import groupby
from pathlib import Path

from .cache import FORMAT, key_for

REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"

MODEL_URL = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}/"

FILES = (
    ("tokenizer.json", 439125, "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"),
    (
        "onnx/model_int8.onnx",
        23903394,
        "b9837c19ce154ff0726d398ee77abbc03a7faf0476c6f93016c84e531be7ebb5",
    ),
)

_QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


def checked_bytes(path: Path, size: int, digest: str) -> bytes:
    """Return only the exact bytes that passed the digest check."""
    if not path.is_file():
        raise ValueError(f"缺少 {path.name}，请运行 scripts/setup_dense.py")
    with path.open("rb") as f:
        data = f.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"{path.name} 校验不通过，请核对版本与下载源")
    return data


class Dense:
    """Exact cosine retrieval over BGE [CLS] embeddings and overlapping windows."""

    def __init__(self, path: str, texts: list[str], *, cache=None, sources=None):
        tokenizer, model = [
            checked_bytes(Path(path) / Path(remote).name, size, digest)
            for remote, size, digest in FILES
        ]
        try:
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise RuntimeError("请安装 requirements-dense.txt 并检查 ONNX Runtime") from exc

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(model, options, providers=["CPUExecutionProvider"])
        self._tokenizer = Tokenizer.from_str(tokenizer.decode())
        self._tokenizer.enable_truncation(max_length=512, stride=64)
        self._count = len(texts)
        matrices, owners = [], []
        # Batch within each source so a changed file cannot alter another file's
        # quantized outputs. Local owner IDs travel with the vectors, not SQLite IDs.
        if sources is None:
            sources = [None] * len(texts)
        for _, group in groupby(enumerate(sources), key=lambda item: item[1]):
            indices = [i for i, _ in group]
            for offset in range(0, len(indices), 128):
                batch = indices[offset : offset + 128]
                chunk = [texts[i] for i in batch]
                matrix, local = self._windows(chunk, cache)
                matrices.append(matrix)
                owners.extend(local + batch[0])
        self._vectors = np.concatenate(matrices) if matrices else None
        self._owners = np.asarray(owners, dtype=np.intp)

    def _windows(self, texts, cache):
        import numpy as np

        # Raw little-endian arrays only, with shape derived from verified input lengths.
        key = key_for("bge", FORMAT, REVISION, FILES, texts)
        saved = cache.get(key, limit=32 * 1024 * 1024) if cache else None
        width = self._session.get_outputs()[0].shape[-1]
        if saved and isinstance(width, int) and len(saved) % (4 * (width + 1)) == 0:
            size = len(saved) // (4 * (width + 1))
            local = np.frombuffer(saved, dtype="<i4", count=size)
            features = np.frombuffer(saved, dtype="<f4", offset=size * 4).reshape(size, width)
            if set(local) == set(range(len(texts))) and np.isfinite(features).all():
                cache.stats["dense_reused"] += len(texts)
                return features, local
        pairs = []
        for i, enc in enumerate(self._tokenizer.encode_batch(texts)):
            pairs.extend((i, part.ids) for part in [enc, *enc.overflowing])
        pairs.sort(key=lambda pair: len(pair[1]))
        matrix = np.concatenate(
            [self._embed([ids for _, ids in pairs[j : j + 8]]) for j in range(0, len(pairs), 8)]
        ).astype("<f4", copy=False)
        local = np.array([i for i, _ in pairs], dtype="<i4")
        if cache:
            cache.stats["dense_encoded"] += len(texts)
            if cache.root is not None:
                cache.put(key, local.tobytes() + matrix.tobytes())
        return matrix, local

    def _embed(self, batch: list[list[int]]):
        import numpy as np

        ids = np.zeros((len(batch), max(map(len, batch))), dtype=np.int64)
        attention = np.zeros_like(ids)
        for i, row in enumerate(batch):
            ids[i, : len(row)] = row
            attention[i, : len(row)] = 1
        features = dict(input_ids=ids, attention_mask=attention, token_type_ids=np.zeros_like(ids))
        output = self._session.run(["last_hidden_state"], features)[0]
        cls = output[:, 0, :]
        return cls / np.maximum(np.linalg.norm(cls, axis=1, keepdims=True), 1e-12)

    def encode_sentences(self, texts):
        """Symmetric short-text vectors, without the retrieval-only query prefix."""
        import numpy as np

        batch = self._tokenizer.encode_batch(texts)
        return np.concatenate(
            [
                self._embed([item.ids for item in batch[i : i + 12]])
                for i in range(0, len(batch), 12)
            ]
        )

    def top(self, query: str, k: int) -> list[tuple[int, float]]:
        if not query.strip() or k <= 0 or not self._count:
            return []
        import numpy as np

        query_ids = self._tokenizer.encode(_QUERY_PREFIX + query.strip()).ids
        vector = self._embed([query_ids])[0]
        scores = np.full(self._count, -np.inf, dtype=np.float32)
        np.maximum.at(scores, self._owners, self._vectors @ vector)
        indices = np.argsort(-scores, kind="stable")[:k]
        return [(int(i), float(scores[i])) for i in indices]
