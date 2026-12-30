"""Independent scoring for the fictional corpus. Uses only standard-library types."""

import math
import re
import unicodedata
from collections import Counter


def normalized(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def contains(text, value):
    value = normalized(value)
    before = r"(?<![\d.])" if value[0].isdigit() else ""
    after = r"(?![\d.]|[.]\d)" if value[-1].isdigit() else ""
    return bool(re.search(before + re.escape(value) + after, normalized(text)))


def structure(sources, rows):
    """Check the fixed fixtures' sequential article numbers and unmerged TSV cells."""
    stats = {k: {"matched": 0, "expected": 0} for k in ("section", "article", "appendix", "cell")}
    for name, source in sources.items():
        entries = [r for r in rows.values() if r["doc"]["key"] == name]
        heading = ""
        article = table_row = 0
        for line in source.splitlines():
            if line.startswith("附表") or re.match(r"^第.+?章 ", line):
                kind = "appendix" if line.startswith("附表") else "section"
                heading = line
                matches = [
                    r
                    for r in entries
                    if r["kind"] == kind and r["text"] == line and r["path"] == heading
                ]
            elif re.match(r"^第.+?条 ", line):
                kind = "article"
                article += 1
                key = f"第{article}条"
                matches = [
                    r
                    for r in entries
                    if r["kind"] == kind
                    and r["text"] == line
                    and r["article"] == key
                    and r["path"] == f"{heading} / {key}"
                ]
            elif "\t" in line:
                table_row += 1
                for col, value in enumerate(line.split("\t"), 1):
                    matches = [
                        r
                        for r in entries
                        if r["kind"] == "cell"
                        and r["text"] == value
                        and r["path"].startswith(heading + " / ")
                        and list(r["cell"][:3]) == [1, table_row, col]
                    ]
                    stats["cell"]["expected"] += 1
                    stats["cell"]["matched"] += len(matches) == 1
                continue
            else:
                continue
            stats[kind]["expected"] += 1
            stats[kind]["matched"] += len(matches) == 1
    return stats


def resolve(case, rows):
    """Map independent source labels to exactly one mounted row, never a ranked hit."""
    targets = []
    for address, value in case.facts:
        matches = []
        for uid, row in rows.items():
            if row["doc"]["key"] != case.project:
                continue
            if isinstance(address, tuple):
                ok = tuple((row.get("cell") or [])[:3]) == address
            else:
                text = normalized(row["text"])
                ok = text.startswith(address) and not text.startswith(address + "之")
            if ok and contains(row["text"], value):
                matches.append(uid)
        if len(matches) != 1:
            raise ValueError(f"评测坐标无法唯一解析，{case.project} / {address} / {value}")
        targets.append(matches[0])
    return targets


def score(case, result, rows):
    context = result["context"]
    status = result["status"]
    refs = result["citations"]
    issued = {c["n"]: c["id"] for c in refs}
    scope = context.get("project", "") == case.project
    wrong = any(c["project"] != case.project for c in refs)
    valid = (
        len(issued) == len(refs)
        and not wrong
        and all(
            c["id"] in rows
            and rows[c["id"]]["doc"]["key"] == c["project"]
            and rows[c["id"]]["text"] == c["text"]
            for c in refs
        )
    )
    checks = {"scope": scope, "citations": valid}
    targets = resolve(case, rows)
    hit_count = 0
    if targets:
        checks["status"] = status == "answered"
        checks["addresses"] = set(issued.values()) == set(targets)
        # A marker concludes the text it supports. Discard generated question labels,
        # so an amount copied from the prompt cannot pass as the answer.
        items = []
        start = 0
        for match in re.finditer(r"\[([1-9]\d*)\]", result["answer"]):
            body = result["answer"][start : match.start()].rsplit("→", 1)[-1]
            items.append((issued.get(int(match[1])), body))
            start = match.end()
        checks["markers"] = [uid for uid, _ in items] == targets
        checks["verbatim"] = (
            all(
                uid in rows and body.strip() and body.strip() in rows[uid]["text"]
                for uid, body in items
            )
            and not result["answer"][start:].strip()
        )
        hit_count = (
            sum(
                any(uid == target and contains(body, value) for uid, body in items)
                for target, (_, value) in zip(targets, case.facts)
            )
            if valid and scope and checks["status"]
            else 0
        )
        checks["values"] = hit_count == len(targets)
        checks["order"] = len(items) == len(targets) and all(
            uid == target and contains(body, value)
            for (uid, body), target, (_, value) in zip(items, targets, case.facts)
        )
    elif case.kind == "open":
        card = context.get("overview") or {}
        outline = card.get("outline") or []
        checks["overview"] = (
            status == "answered"
            and result.get("intent") == "overview"
            and card.get("doc", {}).get("key") == case.project
            and bool(refs)
            and card.get("excerpt", {}).get("id") in issued.values()
        )
        checks["outline"] = bool(outline) and all(
            e["id"] in rows
            and rows[e["id"]]["doc"]["key"] == case.project
            and normalized(e["title"].rstrip("…")) in normalized(rows[e["id"]]["text"])
            for e in outline
        )
    elif case.kind == "missing":
        checks["refusal"] = status == "abstained" and not refs
    else:
        checks["clarify"] = status == "clarify" and not refs and not result["projects"]
        if case.kind == "clear":
            checks["reset"] = context.get("origin") == "clear"
        if case.kind == "choices":
            checks["choices"] = len(context.get("document_choices", [])) >= 2
    calls = result["model_calls"]
    if case.kind in ("open", "article", "choices", "clarify", "clear"):
        checks["local"] = calls == 0 and result["tokens"] == 0
    elif case.kind in ("table", "prose"):
        checks["live"] = calls > 0
    ranks = result.get("ranking") or []
    top = ranks[-1][:5] if ranks and targets else None
    return {
        "kind": case.kind,
        "passed": all(checks.values()),
        "failed_checks": [k for k, ok in checks.items() if not ok],
        "status": status,
        "scope": scope,
        "wrong_file": wrong,
        "points": len(targets),
        "hits": hit_count,
        "all_evidence_at_5": set(targets).issubset(top) if top is not None else None,
        "calls": calls,
        "tokens": result["tokens"],
    }


def summarize(records):
    times = sorted(r["http_ms"] for r in records)
    ranked = [r for r in records if r["all_evidence_at_5"] is not None]
    counts = Counter(r["kind"] for r in records)
    passed = Counter(r["kind"] for r in records if r["passed"])
    return {
        "passed": sum(passed.values()),
        "total": len(records),
        "by_kind": {k: {"passed": passed[k], "total": counts[k]} for k in sorted(counts)},
        "scope_correct": sum(r["scope"] for r in records),
        "wrong_file": sum(r["wrong_file"] for r in records),
        "points_hit": sum(r["hits"] for r in records),
        "points": sum(r["points"] for r in records),
        "ranked": len(ranked),
        "all_evidence_at_5": sum(r["all_evidence_at_5"] for r in ranked),
        "invalid": sum(r["status"] == "invalid" for r in records),
        "false_refusals": sum(r["points"] > 0 and r["status"] == "abstained" for r in records),
        "calls": sum(r["calls"] for r in records),
        "tokens": sum(r["tokens"] for r in records),
        "http_ms": {f"p{p}": times[math.ceil(len(times) * p / 100) - 1] for p in (50, 95)},
    }
