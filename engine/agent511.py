"""Align multi-value extractions to individual retrieval obligations."""

import re
from time import perf_counter

import agent57 as base
import agent59 as earlier
from agent58 import boundaries, extend, operative
from agent510 import gather
from conditions511 import contradicts, distinguish, neighbor_conflict
from memory59 import signal
from plan import weight
from quick510 import partition
from relation import evidence_occurrences, relation_strength
from retrieve59 import window
from routing511 import CHANGE
from service510 import publish
from settings_zh import require

from zhangheng.search import compact, risky

INTERROGATIVE = re.compile(
    r"多少|多[少长久大远高]|几(?:个|项|次|位|家|倍|年|日|月|天|时|人|点|名|份|万元?|成|岁|分|期|级|种|类)|谁|何(?:时|人|处|种|日|地)|什么|哪些|哪[个一儿里天方级种些项类位家]|怎样|如何|怎么|能否|是否|咋|啥|有没有|要不要|能不能|[吗么]$"
)


def demands(plan):
    """Count only explicit independent questions. Retrieval probes are not answer positions."""
    out = []
    for _, part, _ in plan:
        part = part.strip(" ，。?!？")
        if INTERROGATIVE.search(part) and not re.match("(?:不管|无论|先不问|不考虑|不论)", part):
            out.append(part)
    return list(dict.fromkeys(out))


def bundle(s, index):
    q = s["effective"]
    p = s["projects"][0]
    plan = s["plan"]
    needs = demands(plan)
    multi = len(plan) > 1
    context = s["context"]
    subject = context.get("subject", "")
    groups = {"文件": p}
    if subject and (
        len(signal(q)) < 20
        or CHANGE.search(q)
        or re.search("上述|这个|刚才|那个|前者|后者|这里|同样|继续|那种|它|这类", q)
    ):
        groups["前问主题"] = subject[-94:]
    if len(needs) >= 2:
        groups["至少逐项回答"] = len(needs)
    records = []
    passages = []
    seen = set()
    room = 1850 if multi else 1290
    for rank, d in enumerate(s["pools"][0][: 12 if multi else 9]):
        require(d["project"] == p, "材料越界")
        focus = max([q] + [part for _, part, _ in plan], key=lambda t: weight(t, d))
        chunk = window(d, focus, 465 if rank < 3 else 235)
        chap, art = index.outline.by_id[d["id"]]
        title = art or d["title"].split(" / ")[-1]
        label = (
            "【" + title[-20:] + "】"
            if title and title not in (p, "正文") and not chunk.startswith(title)
            else ""
        )
        if (label, chunk) in seen:
            continue
        seen.add((label, chunk))
        if len(chunk) > room and len(records) >= 3:
            continue
        records.append((d, chunk, label + chunk))
        passages.append(label + distinguish(q, chunk))
        room -= len(label) + len(chunk)
    groups["资料"] = {"候选原文": passages}
    return groups, records, needs


def disambiguate(topic, hit, rows, query, near):
    """For a repeated literal, resolve the occurrence against its operative clause.
    Keep numeric boundaries and all comparison prefixes from the verified binding.
    """
    d, a, b = hit
    literal = d["text"][a:b]
    if len(compact(literal)) > 36:
        return hit
    options = []
    for rank, (doc, text, _) in enumerate(rows):
        if literal not in text:
            continue
        for i, j in evidence_occurrences(doc["text"], literal):
            if doc["text"][i:j] != literal or contradicts(query, doc, i, j):
                continue
            if (doc["id"], i, j) != (d["id"], a, b):
                # Do not transfer a positive word into a negated action or a different quantity.
                if re.search(
                    "未|不|无|没|非|超过|少于|低于|高于|小于|大于|至少|至多|不得|以上|以下",
                    doc["text"][max(0, i - 2) : i],
                ):
                    continue
                if re.match(r"[0-9一二三四五六七八九十百]", literal) and doc != d:
                    continue
            l, r = operative(doc["text"], i, j)
            clause = doc["text"][l:r]
            if clause not in text:
                continue
            score = (
                relation_strength(topic, clause)
                + 0.28 * relation_strength(query, clause)
                + 0.065 / (rank + 1)
                + (0.026 if doc["id"] in near else 0)
            )
            if (d, a, b) == (doc, i, j):
                score += 0.025
            options.append((score, (doc, i, j)))
    return max(options, key=lambda x: x[0])[1] if len(options) > 1 else hit


def bind_one(topic, value, rows, query, near=()):
    if type(value) != str or risky(value):
        return "malformed", None
    value = value.strip()
    if value.startswith("【") and "】" in value:
        prefix, tail = value.split("】", 1)
        subset = [r for r in rows if r[2] == prefix + "】" + r[1]]
        if not subset:
            return "unbound", None
        rows = subset
        value = tail.lstrip()
    flag, hit = earlier.align(topic, value, rows)
    if hit and (contradicts(query, *hit) or neighbor_conflict(query, hit, rows)):
        # A repeated literal can occur in different clauses. Never replace a
        # conflicting value with a guessed conclusion.
        return "conflict", None
    if hit:
        second = disambiguate(topic, hit, rows, query, near)
        if second != hit and not neighbor_conflict(query, second, rows):
            hit = second
    return flag, hit


def separate(values, needs, rows):
    """Split a merged quote only at real clause boundaries, without inventing tokens."""
    if not values or len(values) >= len(needs):
        return values
    parts = []
    for value in values:
        if not isinstance(value, str):
            return values
        cleaned = value.strip(" 。，,；;")
        if not any(cleaned in text for _, text, _ in rows):
            return values
        start = 0
        for k, c in boundaries(cleaned):
            phrase = cleaned[start:k].strip()
            if phrase:
                parts.append(phrase)
            start = k + 1
        if cleaned[start:].strip():
            parts.append(cleaned[start:].strip())
    if len(parts) != len(needs) or any(len(compact(x)) < 2 for x in parts):
        return values
    return parts


def attribute(s, rt):
    if not s["context"].get("flexible"):
        patch = earlier.attribute(s, rt)
        patch["pending"] = []
        return patch
    task = rt.context.task
    groups, rows, needs = bundle(s, task.index)
    q = s["effective"]
    start = perf_counter()
    task.calls += 1
    values, usage = task.model.transact("joint", q, groups)
    task.tokens += usage
    task.log("逐项取证", f"{len(rows)} 段 · 明确问点下限 {len(needs)} · {usage} token", start)
    if values == []:
        return dict(bound={}, pending=[], flags={0: "missing"})
    if not values or len(values) > 8:
        return dict(bound={}, pending=[], flags={0: "invalid"})
    # Keep immutable candidate spans until the verification node.
    return dict(flags={}, pending=[], bound={}, payload=(values, needs, rows))


def validate(s, rt):
    task = rt.context.task
    if not s.get("payload"):
        return {}
    values, needs, rows = s["payload"]
    vals = separate(values, needs, rows)
    if len(vals) < len(needs):
        task.log("拦截", f"识别到至少 {len(needs)} 项，只取到 {len(vals)} 项")
        return dict(flags={0: "incomplete"}, bound={})
    if len(vals) != len(values):
        task.log("原文拆项", "在原文分句处恢复合并的摘录")
    plan = []
    bound = {}
    p = s["projects"][0]
    q = s["effective"]
    labels = needs if len(needs) == len(vals) else []
    for i, v in enumerate(vals):
        topic = labels[i] if labels else q
        flag, hit = bind_one(topic, v, rows, q, {t[0]["id"] for t in bound.values()})
        if not hit:
            task.log("拦截", f"第{i + 1}项未通过 · {flag}")
            return dict(bound={}, flags={0: flag})
        d, a, b = hit
        if any((old["id"], l, h) == (d["id"], a, b) for old, l, h in bound.values()):
            task.log("拦截", "多个问点指向同一原文位置，未找到独立证据")
            return dict(bound={}, flags={0: "duplicate"})
        label = topic if labels else f"第{i + 1}项"
        plan.append((p, label, s["context"].get("articles", [])))
        bound[i] = hit
        task.log("核查项", label[:52] + " → " + d["locator"] + " · " + d["text"][a:b][:50])
    patch = dict(
        bound=bound,
        plan=plan,
        pools={i: s["pools"][0] for i in bound},
        flags={i: "ok" for i in bound},
        pending=[],
    )
    return extend(dict(s, pending=list(bound)), rt, patch)


class Work(base.Work, total=False):
    payload: tuple


__all__ = ["gather", "partition", "publish"]
