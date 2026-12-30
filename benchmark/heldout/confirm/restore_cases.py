"""Restore the independent 40-document confirmation set without making requests."""

import argparse
import json
from pathlib import Path

from .. import restore_cases as common
from .. import score

HERE = Path(__file__).resolve().parent
PROMPT_SHA = "a6baab21d3f48f250cb0d01b7da5c1032d809c3d7db60a5b429f9f5782bd1614"
QUESTION_SHA = "2ad2c94cf594df077d5f86c8055c2d0dd62ff5dc5a0a7cfe6d925fa2948759b9"


def templates():
    coords = HERE / "prompts.jsonl"
    common.verify(coords.read_bytes(), PROMPT_SHA, coords.name)
    common.verify((HERE.parent / "score.py").read_bytes(), common.SCORER_SHA, "score.py")
    return list(score.read_jsonl(coords))


def rebuild(manifest, source):
    documents = common.public_texts(manifest, source)
    rows = templates()
    if set(documents) != {row["doc"] for row in rows if row["doc"]}:
        raise ValueError("Use the second release's own 40-document manifest.")
    cases = [common.reconstruct(row, documents) for row in rows]
    score.check_sorted(score.keyed(cases))
    result = "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases).encode("utf8")
    return common.verify(result, QUESTION_SHA, "confirmation questions.jsonl")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = rebuild(args.manifest, args.source)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / "questions.jsonl"
    if path.exists():
        common.verify(path.read_bytes(), QUESTION_SHA, "existing questions.jsonl")
    else:
        with path.open("xb") as f:
            f.write(data)
    print("Verified 357 turns, 430 offsets, and the locked scorer")
    print(path, QUESTION_SHA)


if __name__ == "__main__":
    main()
