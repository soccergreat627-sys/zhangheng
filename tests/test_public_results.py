"""Keep reproducibility assets consistent without fetching any real documents."""

import csv
from hashlib import sha256
from pathlib import Path

import pytest

from benchmark.gazette.restore import manifest
from benchmark.heldout import restore_cases as first
from benchmark.heldout.scope import restore_cases as third
from benchmark.heldout.confirm import restore_cases as second
from benchmark.heldout.score import check_sorted, keyed, read_jsonl

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "name,volume,turns",
    [("first", 96, 870), ("confirm", 40, 357), ("regress", 40, 357), ("scope", 16, 84)],
)
def test_published_artifacts(name, volume, turns):
    confirm = name in ("confirm", "regress")
    package = third if name == "scope" else second if confirm else first
    prompts = package.HERE / "prompts.jsonl"
    assert sha256(prompts.read_bytes()).hexdigest() == package.PROMPT_SHA
    assert sha256((first.HERE / "score.py").read_bytes()).hexdigest() == first.SCORER_SHA
    docs = manifest(confirm, name == "scope")
    assert len(docs) == volume
    rows = keyed(read_jsonl(prompts))
    assert len(rows) == turns
    check_sorted({k: dict(v, facts=v["spans"]) for k, v in rows.items()})
    assert {v["doc"] for v in rows.values() if v["doc"]} == docs.keys()
    folder = ROOT / "docs/results" / name
    with (folder / "turns.csv").open(encoding="utf8", newline="") as f:
        results = keyed(csv.DictReader(f))
    assert results.keys() == rows.keys()
    for key, record in results.items():
        assert record["kind"] == rows[key]["kind"]
        for arm in ("base", "new"):
            points = int(record[arm + "_points"])
            assert points == len(rows[key]["spans"])
            assert 0 <= int(record[arm + "_point_hits"]) <= points
            assert int(record[arm + "_calls"]) in (0, 1, 2)
            assert (int(record[arm + "_calls"]) > 0) == (int(record[arm + "_tokens"]) > 0)
            if int(record[arm + "_ok"]):
                assert not int(record[arm + "_wrong_citation"])
                assert int(record[arm + "_point_hits"]) == points
            assert float(record[arm + "_wall_ms"]) >= 0
