"""Recount the public, non-textual results without keys, documents or ML dependencies."""

import argparse
import csv
from pathlib import Path

from .score import paired, pct, keyed, read_jsonl
from .restore_cases import PROMPT_SHA, verify
from .confirm.restore_cases import PROMPT_SHA as SECOND_SHA


from .scope.restore_cases import PROMPT_SHA as THIRD_SHA


def recount(confirm=False, scope=False, regression=False):
    confirm = confirm or regression
    here = Path(__file__).resolve().parent
    prompts = (here / "confirm" if confirm else here) / "prompts.jsonl"
    if scope:
        prompts = here / "scope" / "prompts.jsonl"
    verify(
        prompts.read_bytes(),
        THIRD_SHA if scope else SECOND_SHA if confirm else PROMPT_SHA,
        prompts.name,
    )
    questions = keyed(read_jsonl(prompts))
    name = "scope" if scope else "regress" if regression else "confirm" if confirm else "first"
    sheet = here.parents[1] / "docs" / "results" / name / "turns.csv"
    with sheet.open(encoding="utf8", newline="") as csvfile:
        results = keyed(csv.DictReader(csvfile))
    if results.keys() != questions.keys():
        raise ValueError("Unexpected or missing turns")
    for key in questions:
        if questions[key]["kind"] != results[key]["kind"]:
            raise ValueError("Turn type mismatch")
    report = {}
    for kind in ("all", *sorted({q["kind"] for q in questions.values()})):
        ids = [i for i, q in questions.items() if kind == "all" or q["kind"] == kind]
        arms = {}
        block = dict(n=len(ids))
        for arm in ("base", "new"):
            arms[arm] = [
                dict(id=k, session=questions[k]["session"], ok=bool(int(results[k][arm + "_ok"])))
                for k in ids
            ]

            def total(field):
                return sum(int(results[k][arm + "_" + field]) for k in ids)

            latencies = [float(results[k][arm + "_wall_ms"]) for k in ids]
            block[arm] = dict(
                passed=total("ok"),
                scope=total("scope"),
                wrong_citation=total("wrong_citation"),
                hit=total("point_hits"),
                points=total("points"),
                calls=total("calls"),
                tokens=total("tokens"),
                p50=pct(latencies, 0.5),
                p95=pct(latencies, 0.95),
            )
        block["paired"] = paired(arms["base"], arms["new"])
        report[kind] = block
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    cohort = p.add_mutually_exclusive_group()
    for flag in ("--confirm", "--scope", "--regression"):
        cohort.add_argument(flag, action="store_true")
    for kind, values in recount(**vars(p.parse_args())).items():
        print(kind, values)
