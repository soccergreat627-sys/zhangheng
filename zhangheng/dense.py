"Opt-in CPU retrieval. No imports of optional packages or network I/O at import."

from __future__ import annotations

import hashlib
from pathlib import Path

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

    def __init__(self, path: str, texts: list[str]):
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
        # Limit temporary encodings and group windows of similar length for padding.
        for start in range(0, len(texts), 128):
            pairs = []
            for i, enc in enumerate(
                self._tokenizer.encode_batch(texts[start : start + 128]), start
            ):
                pairs.extend((i, part.ids) for part in [enc, *enc.overflowing])
            pairs.sort(key=lambda pair: len(pair[1]))
            for j in range(0, len(pairs), 8):
                batch = pairs[j : j + 8]
                matrices.append(self._embed([ids for _, ids in batch]))
                owners.extend(i for i, _ in batch)
        self._vectors = np.concatenate(matrices) if matrices else None
        self._owners = np.asarray(owners, dtype=np.intp)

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
