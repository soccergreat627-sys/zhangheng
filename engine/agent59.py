"""Recover short numeric answers and check the local evidence."""

import re
from time import perf_counter

import agent57 as frozen
from agent58 import extend
from read57 import bind
from relation import evidence_occurrences
from retrieve59 import arrange, gather, partition

from zhangheng.search import compact, risky


def align(q, value, rows):
    reason, found = bind(q, value, rows)
    if found or reason != "unbound" or type(value) != str or risky(value):
        return reason, found
    # An abbreviated answer can omit modifiers between a copied subject and a quantity.
    # Only a unique, verbatim quantity with an unambiguous local context may be recovered.
    if re.search(r"未|无|不|否|除|低于|超过|以上|以下|至多|至少|大于|小于|至|高于|[<>]", value):
        return reason, None
    matches = list(
        re.finditer(
            r"\d+(?:\.\d+)?\s*(?:万|亿|千)?(?:元|人|日|天|个月|月|年|次|学分|分|项|小时|公里|个|份|[%％])",
            value,
        )
    )
    if len(matches) != 1:
        return reason, None
    m = matches[0]
    other = value[: m.start()] + value[m.end() :]
    if re.search(r"\d", other) or len(other) > 18:
        return reason, None
    options = []
    for d, shown, h in rows:
        for a, b in evidence_occurrences(d["text"], m[0]):
            around = d["text"][max(0, a - 46) : b + 24]
            if d["text"][a:b] not in shown:
                continue
            tokens = set(compact(other))
            if tokens and len(tokens & set(compact(around))) < 0.80 * len(tokens):
                continue
            options.append((d, shown, h))
    if len(options) != 1:
        return reason, None
    return bind(q, m[0], options)


def read_tasks(s, rt, repair=False):
    task = rt.context.task
    obj, refs = arrange(s, task.index, repair)
    t = perf_counter()
    task.calls += 1
    # One request serves all independent tasks. A repair cannot rewrite a successful task.
    q = s["question"] if not repair else "；".join(q for key, q in obj["任务"])
    values, usage = task.model.transact("repair" if repair else "read", q, obj)
    task.tokens += usage
    bound = dict(s["bound"])
    flags = dict(s["flags"])
    retry = []
    for j, i in enumerate(s["pending"]):
        p, topic, articles = s["plan"][i]
        v = values[j] if values is not None and len(values) == len(refs) else False
        flag, hit = align(topic, v, refs[j])
        flags[i] = flag
        if hit:
            bound[i] = hit
            d, a, b = hit
            task.log("核查项", topic[:64] + " → " + d["locator"] + " · " + d["text"][a:b][:54])
        elif not repair and flag != "missing":
            retry.append(i)
        else:
            task.log("缺失问点", topic[:64] + " · " + flag)
    if "missing" in flags.values():
        retry = []
    task.log("局部重读" if repair else "逐项取证", f"{len(refs)} 项 · {usage} token", t)
    return extend(s, rt, dict(flags=flags, bound=bound, pending=retry))


def attribute(s, rt):
    return read_tasks(s, rt)


def publish(s, rt):
    return frozen.publish(s, rt)


__all__ = ["gather", "partition"]
