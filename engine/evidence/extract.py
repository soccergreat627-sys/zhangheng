"All output is copied from a document span. Never resolve a bare model number as a row ID."

import re

from engine.evidence.normalization import norm
from engine.evidence.relations import evidence_occurrences, relation_strength
from zhangheng.search import compact, risky


def bind(q, value, rows):
    if value is None:
        return "missing", None
    if type(value) != str:
        return "malformed", None
    val = value.strip(' \t\n。；;“”"')
    if not val or val.lower() in {
        "null",
        "无依据",
        "无法确定",
        "未说明",
        "文中未提及",
        "未提供",
        "不详",
        "无答案",
        "未提及",
    }:
        return "missing", None
    if len(val) > 200 or risky(val) or not compact(val):
        return "malformed", None
    hits = []
    for rank, (d, shown, _) in enumerate(rows):
        if risky(d["text"]) or norm(val) not in norm(shown):
            continue
        # At the start of a numbered list, a four-digit year following an ordinal
        # marker is not the fractional part of the list number.
        mark = re.match(r"^\s*\d{1,3}[.．](?=\d{4}年)", d["text"])
        offset = mark.end() if mark and re.match(r"^\d{4}年", val) else 0
        for a, b in evidence_occurrences(d["text"][offset:], val):
            a += offset
            b += offset
            t = d["text"]
            # A copied suffix must not lose a leading negative or a numeric comparator.
            if re.match(r"[\d一二三四五六七八九十百千万两零]", t[a:b]):
                if re.search("[一二三四五六七八九十百千万两零]$", t[:a]) and not t[a].isdigit():
                    continue
                op = re.search(
                    r"(?:不得|不能|不应|应当|应|须|不)?(?:低于|少于|超过|高于|满|大于|小于|多于|至少|至多|最多|最少|不满|以上|以下)$",
                    t[:a],
                )
                if op:
                    a = op.start()
                ext = re.match(
                    r"(?:个工作日|工作日|日历天|自然日|个月|小时|分钟|万元|亿元|元|天|日|年|月|次|人|倍|%|％)?(?:以上|以内|以下|之前|之后|之内|内|前|后)?",
                    t[b:],
                )
                b += len(ext[0])
            if t[a:b] not in shown:
                continue
            around = t[max(0, a - 52) : b + 24]
            hits.append((relation_strength(q, around) + 0.29 / (rank + 1), -rank, -a, d, a, b))
    if not hits:
        return "unbound", None
    _, _, _, d, a, b = max(hits, key=lambda z: z[:3])
    return "ok", (d, a, b)
