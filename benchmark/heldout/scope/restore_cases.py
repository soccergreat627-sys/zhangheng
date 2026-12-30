"""Restore the independent 16-document scope set without making requests."""

import argparse
import json
from pathlib import Path

from .. import restore_cases as common
from .. import score

HERE = Path(__file__).resolve().parent
PROMPT_SHA = "4800a0f563703719bddde336311755d38ef2f1c3a3843e24971f0838100aa544"
QUESTION_SHA = "88b1124fa54861579c05fa85f7ee0035f207d5943aa24239ac7f237dc6d2dd5c"


def templates():
    coords = HERE / "prompts.jsonl"
    common.verify(coords.read_bytes(), PROMPT_SHA, coords.name)
    common.verify((HERE.parent / "score.py").read_bytes(), common.SCORER_SHA, "score.py")
    return list(score.read_jsonl(coords))


def rebuild(manifest, source):
    documents = common.public_texts(manifest, source)
    rows = templates()
    if set(documents) != {row["doc"] for row in rows if row["doc"]}:
        raise ValueError("Use the scope evaluation's own 16-document manifest.")
    cases = [common.reconstruct(row, documents) for row in rows]
    score.check_sorted(score.keyed(cases))
    result = "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases).encode("utf8")
    return common.verify(result, QUESTION_SHA, "scope questions.jsonl")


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
    print("Verified 84 turns, 47 offsets, and the locked scorer")
    print(path, QUESTION_SHA)


if __name__ == "__main__":
    main()
