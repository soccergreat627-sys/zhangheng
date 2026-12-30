"""Fetch just the pinned public BGE tokenizer and weights, validating before use."""

import argparse
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zhangheng.dense import FILES, MODEL_URL, checked_bytes


def install(root: Path, verify_only: bool) -> None:
    if not verify_only:
        root.mkdir(parents=True, exist_ok=True)
    for remote, size, digest in FILES:
        destination = root / Path(remote).name
        if destination.exists() or verify_only:
            checked_bytes(destination, size, digest)
        else:
            # Atomic rename only after checking both length and hash.
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                staged = Path(tmp) / destination.name
                with urlopen(MODEL_URL + remote, timeout=90) as stream:
                    staged.write_bytes(stream.read(size + 1))
                checked_bytes(staged, size, digest)
                staged.replace(destination)
        print(f"SHA-256 OK  {destination.name}  {size:,} bytes")
    print("ZH_DENSE_PATH =", root.resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path("models/bge-small-zh-v1.5"))
    parser.add_argument("--verify-only", action="store_true", help="check local files offline")
    args = parser.parse_args()
    try:
        install(args.dir, args.verify_only)
    except (ValueError, OSError) as error:
        parser.exit(1, f"模型准备失败，{error}\n")
