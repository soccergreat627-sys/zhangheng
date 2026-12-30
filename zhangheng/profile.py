"""Opt-in local model discovery. No provider URLs or cloud credentials in this file."""

import json
from pathlib import Path

KEYS = {"structure_model": "structure", "entity_model": "condition", "reranker": "rank"}


def resolve_models(args, home=None):
    """Explicit flags win. The profile may only point to existing local model directories."""
    result = dict(args)
    root = result.pop("model_dir", None)
    skip = result.pop("no_profile", False)
    home = Path(home or Path.home() / ".zhangheng")
    path = home / "models.json"
    config = {}
    if not skip and root is None:
        if path.is_file():
            try:
                config = json.loads(path.read_text(encoding="utf-8-sig"))
            except (ValueError, OSError):
                raise ValueError("无法读取本机 models.json，可用 --no-profile 跳过") from None
            if not isinstance(config, dict) or set(config) - {"model_dir", "dense_path"}:
                raise ValueError("models.json 只接受 model_dir 和 dense_path")
            for key, value in config.items():
                if (
                    not isinstance(value, str)
                    or not Path(value).is_absolute()
                    or value.startswith(("//", "\\\\"))
                ):
                    raise ValueError("models.json 需要本机绝对目录")
            root = config.get("model_dir")
        elif (home / "models").is_dir():
            root = home / "models"
    if root:
        for key, sub in KEYS.items():
            if not result.get(key):
                result[key] = Path(root) / sub
            if not Path(result[key]).is_dir():
                raise ValueError(f"缺少 {sub} 模型，请检查 --model-dir 或使用 --no-profile")
    if not result.get("dense_path") and config.get("dense_path"):
        result["dense_path"] = config["dense_path"]
    return result
