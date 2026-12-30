"""One-time offline migration of the original catalog, entity and ranking checkpoints.

This converter reads the local H5 arrays and three trusted tensor deltas only. It does
not import Python programs, pickle files or configuration from the legacy project.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .legacy import INPUTS, FORMAT, LABELS, check_digest, file_digest

BASE_WEIGHTS = "bert_ner_incremental_12_24weights.h5"


def h5_key(name):
    """Map PyTorch parameter names to Keras dataset names in the original export."""
    if name.startswith("head."):
        leaf = {"head.weight": "kernel", "head.bias": "bias"}[name]
        return f"dense/catalog_extractor/dense/{leaf}:0"
    if not name.startswith("backbone."):
        raise ValueError("unexpected encoder parameter")
    key = name[len("backbone.") :].replace(".", "/")
    key = re.sub(r"layer/([0-9]+)", r"layer_._\1", key)
    if "/LayerNorm/" in key:
        key = key.replace("/weight", "/gamma").replace("/bias", "/beta")
    elif key.startswith(("embeddings/token", "embeddings/position")):
        key = key.replace("/weight", "/embeddings")
    elif not key.startswith("embeddings/"):
        key = key.replace("/weight", "/kernel")
    return "tf_bert_model/tf_bert_model/bert/" + key + ":0"


def _copy(parameter, value, name):
    import torch

    if (
        parameter.shape != value.shape
        or parameter.dtype != value.dtype
        or not torch.isfinite(value).all().item()
    ):
        raise ValueError(f"Incompatible tensor {name}")
    parameter.copy_(value)


def _load_h5(model, path):
    import h5py
    import torch

    with h5py.File(path, "r") as source, torch.no_grad():
        for name, parameter in model.named_parameters():
            key = h5_key(name)
            raw = source[key][()]
            if key.endswith("/kernel:0"):
                raw = raw.T
            _copy(parameter, torch.from_numpy(raw), name)


def _apply(model, path, task):
    import torch
    from safetensors.torch import load_file

    trained_layers = (10, 11) if task == "condition" else (11,)
    prefixes = ("head.", *(f"backbone.encoder.layer.{i}." for i in trained_layers))
    expected = {n: p for n, p in model.named_parameters() if n.startswith(prefixes)}
    delta = load_file(str(path))
    converted = {}
    for key, value in delta.items():
        if task == "structure" and key.startswith("out."):
            key = "head." + key[4:]
        if task == "rank" and key.startswith("last_layer."):
            key = "backbone.encoder.layer.11." + key[len("last_layer.") :]
        if key in converted:
            raise ValueError("duplicate trained tensor")
        converted[key] = value
    if set(converted) != set(expected):
        raise ValueError(f"Incomplete or unexpected {task} adapter")
    with torch.no_grad():
        for name, parameter in expected.items():
            _copy(parameter, converted[name], name)
    return len(expected)


def _save(folder, model, task, vocab, config, count):
    from safetensors.torch import save_file

    folder.mkdir()
    (folder / "vocab.txt").write_bytes(vocab.read_bytes())
    (folder / "bert_config.json").write_bytes(config.read_bytes())
    file = folder / "model.safetensors"
    save_file(model.state_dict(), str(file), metadata={"task": task, "format": FORMAT})
    manifest = {
        "format": FORMAT,
        "task": task,
        "labels": LABELS[task],
        "trained_tensors": count,
        "tensor_count": len(model.state_dict()),
        "parameters": sum(x.numel() for x in model.parameters()),
        "sha256": file_digest(file),
        "base_sha256": INPUTS[BASE_WEIGHTS],
        "delta_sha256": INPUTS[task],
    }
    (folder / "legacy.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def convert(base, project, output):
    """Build each task from the same audited encoder, never from a previous task's delta."""
    from .legacy import make_model, make_head
    import torch

    base, project, output = map(Path, (base, project, output))
    if output.exists():
        raise FileExistsError(f"请指定尚不存在的输出目录 {output}")
    bert = base / "chinese_L-12_H-768_A-12"
    inputs = {
        "vocab.txt": bert / "vocab.txt",
        "bert_config.json": bert / "bert_config.json",
        BASE_WEIGHTS: base / BASE_WEIGHTS,
        "structure": project / "wordbert/catalog.safetensors",
        "condition": project / ".local/word6/entities/entities.safetensors",
        "rank": project / ".local/word514/bert/cross_last.safetensors",
    }
    for key, path in inputs.items():
        check_digest(path, INPUTS[key])
    output.parent.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(2)
    result = {}
    with TemporaryDirectory(dir=output.parent) as tmp:
        staging = Path(tmp) / "models"
        staging.mkdir()
        model = make_model(bert, "structure")
        _load_h5(model, inputs[BASE_WEIGHTS])
        # Structure and rank replace layer 11 only. Apply the two-layer
        # condition model last, so no condition-specific layer enters ranking.
        for task in ("structure", "rank", "condition"):
            model.head = make_head(model.backbone, task)
            count = _apply(model, inputs[task], task)
            result[task] = _save(
                staging / task, model, task, inputs["vocab.txt"], inputs["bert_config.json"], count
            )
        staging.rename(output)
    return result


def main():
    ap = argparse.ArgumentParser(description="将原版 H5 与三套独立增量离线转换为完整模型目录")
    ap.add_argument("--base", type=Path, required=True, help="含原始 H5 和词表的目录")
    ap.add_argument("--project", type=Path, required=True, help="含增量的旧版工程根目录")
    ap.add_argument("--output", type=Path, required=True, help="尚不存在的输出目录")
    opts = ap.parse_args()
    print(json.dumps(convert(opts.base, opts.project, opts.output), indent=2))


if __name__ == "__main__":
    main()
