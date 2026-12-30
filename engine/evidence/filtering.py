"Document-relative scope and condition alignment. All published spans still require local binding."

import re
import unicodedata
from functools import lru_cache
from time import perf_counter

from engine.evidence import verification
from engine.evidence.conditions import QUANT, facts, relation
from engine.evidence.verification import recover
from engine.memory.records import terms
from engine.models.settings import require
from engine.retrieval.expansion import bundle
from engine.retrieval.expansion import gather as first_pass
from engine.routing.references import number
from zhangheng.search import risky

ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}

GROUP = re.compile(
    r"(?<![A-Z0-9])第?([一二三四五六七八九十\d]{1,3}|[IVX]{1,5}|[甲乙丙丁戊己庚辛壬癸A-Z])(?:等)?(等级|级别|级|档次|档|类|组|种|批次|批|等|区|阶段)"
)


def nf(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s).upper())


@lru_cache(16000)
def categories(s):
    tags = set()
    for m in GROUP.finditer(nf(s)):
        key = {"级别": "级", "等级": "级", "档次": "档", "批次": "批"}.get(m[2], m[2])
        value = m[1]
        if re.fullmatch("[一二三四五六七八九十0-9]+", value):
            value = str(number(value))
        elif value in ROMAN:
            value = str(ROMAN[value])
        if key == "种" and not m[0].startswith("第"):
            continue
        tags.add((key, value))
    return frozenset(tags)


def tier_relation(query, text, path):
    """Use the closest unambiguous governing section before incidental references."""
    q = categories(query)
    if not q:
        return 0
    scores = []
    for key in sorted(set(k for k, _ in q)):
        wanted = {v for k, v in q if k == key}
        for label in [*reversed(path), text]:
            seen = {v for k, v in categories(label) if k == key}
            if not seen:
                continue
            if len(seen) == 1 and len(wanted) == 1:
                scores.append(1 if seen == wanted else -1)
            elif wanted & seen:
                scores.append(0.15)
            break
    return min(scores, default=0)


UNIT = r"(?:个?工作日|小时|分钟|名|平方米|公顷|万元|元|公里|千米|个月|周岁|岁|年|天|日|月|人|家|分|次|%|吨|亩)"

RANGE = re.compile(
    r"(?<![\d.])(\d+(?:\.\d+)?)(?:(" + UNIT + r"))?(?:至|到|—|~|[-–])(\d+(?:\.\d+)?)(" + UNIT + ")"
)


def units(text):
    return nf(text).replace("周岁", "岁").replace("平方米", "平米").replace("千米", "公里")


def numeric(query, path, text):
    """Score only comparable observed facts. Upper/lower bounds within one clause are conjunctive."""
    q = units(query)
    known = facts(q)
    for k, v in re.findall(r"(\d+(?:\.\d+)?)(平米|亩|公顷|吨)", q):
        known[v] = float(k)
    if not known:
        return 0
    scores = []
    for raw in [text, *reversed(path)]:
        for clause in re.split("[；;。！？\n]", units(raw)):
            if not clause or re.search("除外|不含|或者|任一|任意|分别", clause):
                continue
            signals = [relation(m, known) for m in QUANT.finditer(clause)]
            for match in RANGE.finditer(clause):
                a, u, b, v = match.groups()
                if u and u != v or v not in known:
                    continue
                amount = known[v]
                scale = 10000 if v == "万元" else 1
                if amount is not None:
                    signals.append(1 if float(a) * scale <= amount <= float(b) * scale else -1)
            if -1 in signals:
                scores.append(-1)
            elif 1 in signals:
                scores.append(1)
        if scores:
            break
    if not scores:
        return 0
    return 1 if min(scores) > 0 else -1 if max(scores) < 0 else 0.1


def indicators(q, text, path):
    tier = tier_relation(q, text, path)
    num = numeric(q, path, text)
    return tier, num


def affinity(q, text, path):
    words = terms(q)
    hits = words & terms(text)
    heading = words & terms(" ".join(path))
    return min(1.0, sum(len(k) - 1 for k in hits) / max(6, len(words))) + 0.42 * min(
        1, len(heading) / max(4, len(words))
    )


def head(idx, i):
    meta = idx.meta.get(i, {})
    path = tuple(meta.get("path_labels", ()))
    lead = meta.get("links", {}).get("lead", [])
    if lead:
        item = idx.lookup[lead[0]]
        if (
            item["source"] == idx.lookup[i]["source"]
            and len(item["text"]) <= 60
            and item["text"] not in path
        ):
            path += (item["text"],)
    return path


def select(s, task, idx, seq):
    q = s["effective"]
    c = s["context"]
    p = s["projects"][0]
    wanted = categories(q)
    known = facts(q)
    axes = [a for a in c.get("question_facets", []) if len(a) > 2][:6]
    if not (wanted or known or len(axes) > 1):
        return seq
    # For an explicit class, also consider passages whose *parent*, not the leaf, carries that class.
    docs = {d["id"]: d for d in seq}
    if wanted and not c.get("articles") and hasattr(idx, "context_index"):
        lo, hi = idx.context_index.files[p]
        siblings = []
        for d in idx.docs[lo:hi]:
            if d["project"] != p or d["id"] in docs:
                continue
            path = head(idx, d["id"])
            if tier_relation(q, d["text"], path) != 1:
                continue
            score = affinity(q, d["text"], path)
            if score > 0:
                siblings.append((score, d))
        for _, d in sorted(siblings, key=lambda item: -item[0])[:8]:
            docs[d["id"]] = d
    scored = []
    match = 0
    for rank, d in enumerate(docs.values()):
        path = head(idx, d["id"])
        t = d["text"]
        level, num = indicators(q, t, path)
        match += level == 1
        lexical = affinity(q, t, path) if rank >= len(seq) or level else 0
        base = 1.0 / (1 + rank * 0.19) + 1.05 * level + 0.43 * num + 0.55 * lexical
        scored.append((base, d, level))
    # Lift candidates covering separate subquestions, while preserving shared passages.
    ordered = sorted(scored, key=lambda r: -r[0])
    chosen = []
    for sub in axes:
        if len(axes) < 2:
            break
        eligible = [
            (weight + affinity(sub, d["text"], ()), d) for weight, d, lv in ordered if lv >= 0
        ]
        if eligible:
            d = max(eligible, key=lambda r: r[0])[1]
            if d not in chosen:
                chosen.append(d)
    keep = []
    for d in [item[1] for item in ordered[:2]] + chosen + [item[1] for item in ordered]:
        if d not in keep:
            keep.append(d)
    if match:
        banned = {d["id"] for _, d, lv in ordered if lv < 0}
        keep = [d for d in keep if d["id"] not in banned]
    task.log(
        "条件对齐", f"命中等级路径 {match} 段，比较 {len(axes)} 个问项，同文件候选 {len(keep)} 段"
    )
    return keep[:20] or seq


def gather(s, rt):
    task = rt.context.task
    res = first_pass(s, rt)
    if (
        s["direct"]
        or not s["context"].get("flexible")
        or res.get("status")
        or getattr(task.model, "drop", "") == "conditions"
    ):
        return res
    seq = select(s, task, task.index, res["pools"][0])
    require(all(d["project"] == s["projects"][0] for d in seq), "条件筛选越界")
    task.ranking[-1] = [d["id"] for d in seq]
    res["pools"] = {0: seq}
    return res


def read_spans(s, rt, wide=False):
    task = rt.context.task
    groups, records, needs = bundle(s, rt, wide)
    if not records:
        return dict(bound={}, pending=[], flags={0: "missing"})
    c = s["context"]
    q = s["effective"]
    if wide:
        groups["逐项核对"] = needs
    axes = c.get("question_facets", [])
    if (
        len(axes) > 1
        and len(axes) <= 6
        and sum(map(len, axes)) < 145
        and all(not risky(a) for a in axes)
    ):
        # Use the actual predicates for disambiguating parallel clauses, never model-generated claims.
        if c.get("inherited_facets") or ("、" in q and len(needs) < len(axes)):
            groups["待核对问项"] = axes
    if categories(q) or facts(q) or re.search("除外|例外|前提|分别|不适用", q):
        groups["核验"] = (
            "主体、档次和适用范围一致才取值，区分上下限与例外。相同数字逐项找各自依据。"
        )
    start = perf_counter()
    task.calls += 1
    values, used = task.model.transact("ground", q, groups)
    used = task.record_usage(used)
    task.log("条件复核" if wide else "逐项取证", f"{len(records)} 段 · {used} token", start)
    if not values:
        return dict(flags={0: "missing" if values == [] else "invalid"}, bound={}, pending=[])
    values = [recover(value, records) for value in values]
    return dict(
        flags={},
        bound={},
        pending=[],
        pools={0: [r[0] for r in records]},
        payload=(values, needs, records),
    )


def attribute(s, rt):
    if (
        not s["context"].get("flexible")
        or getattr(rt.context.task.model, "drop", "") == "conditions"
    ):
        return verification.attribute(s, rt)
    return read_spans(s, rt)


def guard(s, rt, result):
    if not result.get("bound") or not categories(s["effective"]):
        return result
    idx = rt.context.task.index
    for d, x, y in result["bound"].values():
        if tier_relation(s["effective"], d["text"], head(idx, d["id"])) < 0:
            rt.context.task.log("拦截", "答案所在层级与当前限定冲突")
            return dict(flags={0: "incomplete"}, bound={}, pending=[])
    return result


def validate(s, rt):
    result = verification.validate(s, rt)
    if (
        not s["context"].get("flexible")
        or getattr(rt.context.task.model, "drop", "") == "conditions"
    ):
        return result
    return guard(s, rt, result)


def reconcile(s, rt):
    return (
        guard(s, rt, verification.reconcile(s, rt))
        if getattr(rt.context.task.model, "drop", "") != "conditions"
        else verification.reconcile(s, rt)
    )
