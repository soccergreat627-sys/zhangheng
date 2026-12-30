"""Rebuild the fixed public benchmark locally from verified paragraph coordinates."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

if __package__:
    from .score import check_sorted, compact, digest, has, keyed, read_jsonl
else:
    from score import check_sorted, compact, digest, has, keyed, read_jsonl

HERE = Path(__file__).resolve().parent
QUESTION_SHA = "3d09aeb86b20d0a910d26d4d09f56fa4241540547f3204edf07891cb5eb9c281"
PROMPT_SHA = "0d480f903fbc456dac8c72da0a02dc99e6987a3e2f8919aeece4e7048dd2cc1f"
SCORER_SHA = "bd5f737a9c570f7f365877fbec1b3640b4d02972ec06840db667999e689a29b5"


def verify(data: bytes, checksum: str, name: str) -> bytes:
    if hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError(f"Digest mismatch for {name}. Use the pinned release with LF endings.")
    return data


def public_texts(manifest, source):
    with manifest.open(encoding="utf-8-sig", newline="") as records:
        files = keyed(csv.DictReader(records))
    documents = {}
    for identifier, record in files.items():
        title, filename = record["title"], record["filename"]
        if Path(filename).name != filename or filename != title + ".txt":
            raise ValueError(f"Unexpected manifest path for {identifier}")
        path = source / filename
        data = verify(path.read_bytes(), record["sha256"], identifier)
        documents[identifier] = (title, record["sha256"], data.decode("utf8").splitlines())
    return documents


def reconstruct(template, documents):
    data = {k: template[k] for k in ("id", "session", "turn", "question", "kind", "tags")}
    identifier = template["doc"]
    title, sha, lines = documents[identifier] if identifier else ("", "", [])
    if sha != template["sha256"]:
        raise ValueError(f"Source hash differs from the locked case at {template['id']}")
    facts = []
    for line_number, start, stop in template["spans"]:
        if not 1 <= line_number <= len(lines):
            raise ValueError("Invalid 1-based line number")
        line = lines[line_number - 1]
        if not 0 <= start < stop <= len(line):
            raise ValueError("Invalid Unicode code-point offsets")
        value = line[start:stop]
        if template["kind"] == "article":
            value = compact(value)
        if not has(line, value) or has(template["question"], value):
            raise ValueError(f"Missing or leaked target at {template['id']}")
        facts.append({"row": digest(line), "value": value})
    return dict(data, project=title, sha256=sha, facts=facts)


def rebuild(manifest, source):
    verify((HERE / "score.py").read_bytes(), SCORER_SHA, "score.py")
    coords = HERE / "prompts.jsonl"
    verify(coords.read_bytes(), PROMPT_SHA, coords.name)
    documents = public_texts(manifest, source)
    templates = list(read_jsonl(coords))
    if set(documents) != {t["doc"] for t in templates if t["doc"]}:
        raise ValueError("Use the provided manifest without adding or removing documents.")
    cases = [reconstruct(t, documents) for t in templates]
    check_sorted(keyed(cases))
    output = "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases).encode("utf8")
    return verify(output, QUESTION_SHA, "reconstructed questions.jsonl")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="CSV of named government source files")
    parser.add_argument("source", type=Path, help="Folder containing the reconstructed text files")
    parser.add_argument("output", type=Path, help="Local run directory outside the repository")
    args = parser.parse_args()
    data = rebuild(args.manifest, args.source)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / "questions.jsonl"
    if path.exists():
        verify(path.read_bytes(), QUESTION_SHA, "existing questions.jsonl")
    else:
        with path.open("xb") as file:
            file.write(data)
    print("Verified 870 turns, 954 offsets, and the locked scorer")
    print(path, QUESTION_SHA)


if __name__ == "__main__":
    main()
