"""Recompute non-generative comparisons and export only scalar per-turn outcomes."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from hashlib import sha256
import json
from math import log2
from pathlib import Path

from .restore_cases import QUESTION_SHA
from .confirm.restore_cases import QUESTION_SHA as CONFIRM_SHA
from .score import keyed, read_jsonl, versions


def retrieval(ranking, targets):
    relevant = set(targets)
    order = ranking[-1] if ranking else []
    positions = [i for i, v in enumerate(order) if v in relevant]
    dcg = sum(1 / log2(i + 2) for i in positions if i < 5)
    ideal = sum(1 / log2(i + 2) for i in range(min(5, len(relevant))))
    return dict(
        top1=int(0 in positions),
        all5=int(relevant.issubset(order[:5])),
        rr=1 / (1 + min(positions)) if positions else 0,
        ndcg5=dcg / ideal,
    )


def run(folder, ablation, destination):
    questions = folder / "questions.jsonl"
    if sha256(questions.read_bytes()).hexdigest() not in (QUESTION_SHA, CONFIRM_SHA):
        raise ValueError("Use the locked question set")
    cases = keyed(read_jsonl(questions))
    index = versions(folder, "new")
    arms = {arm: keyed(read_jsonl(folder / f"{arm}.graded.jsonl")) for arm in ("base", "new")}
    compared = keyed(read_jsonl(ablation))
    if any(rows.keys() != cases.keys() for rows in (*arms.values(), compared)):
        raise ValueError("Missing or unexpected turn")
    groups = defaultdict(list)
    rows = []
    for key, case in cases.items():
        row = {"id": key, "kind": case["kind"]}
        result = compared[key]
        if not result["verified"]:
            raise ValueError("Run ablate with --no-intent --verify-ranker")
        for arm, records in arms.items():
            record = records[key]
            for attr in (
                "ok",
                "scope",
                "wrong_citation",
                "point_hits",
                "points",
                "calls",
                "tokens",
                "wall_ms",
            ):
                v = record[attr]
                if type(v) not in (bool, int, float):
                    raise ValueError("Unverified metric")
                row[f"{arm}_{attr}"] = int(v) if type(v) == bool else v
        project = index.scope(case)
        for prefix in ("no_intent", "original_scope"):
            route = result[prefix]
            row[prefix + "_match"] = int(
                route["project"] == project and route["choices"] == int(bool(project))
            )
            row[prefix + "_direct"] = int(route["direct"])
            row[prefix + "_overview"] = int(route["overview"])
        targets = index.addresses(case)
        row["ranker_called"] = int(result["used"])
        if targets:
            for name in ("no_ranker", "replay"):
                for k, value in retrieval(result[name], targets).items():
                    row[name + "_" + k] = round(value, 7)
            if result["used"]:
                groups["used_with_evidence"].append(row)
        groups[case["kind"]].append(row)
        groups["all"].append(row)
        rows.append(row)
    with destination.open("x", encoding="utf-8", newline="") as output:
        keys = dict.fromkeys(k for row in rows for k in row)
        writer = csv.DictWriter(output, keys, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for group, values in groups.items():
        totals = {"n": len(values)}
        for name in keys:
            if name.startswith(("base", "new")) or name in ("id", "kind"):
                continue
            data = [r[name] for r in values if name in r]
            if not data:
                continue
            if name.endswith(("ndcg5", "_rr")):
                totals[name] = round(sum(data) / len(data), 5)
            else:
                totals[name] = sum(data)
        print(group, json.dumps(totals))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("ablation", type=Path)
    p.add_argument("destination", type=Path)
    args = p.parse_args()
    run(args.folder, args.ablation, args.destination)


if __name__ == "__main__":
    main()
