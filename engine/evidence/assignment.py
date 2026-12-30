"Constrained source assignments. No answer text is synthesized from entity tags or metadata."

import math
import re
from functools import lru_cache

from engine.documents.context import normalize
from engine.evidence.conditions import contradicts, neighbor_conflict
from engine.evidence.extract import bind
from engine.evidence.literal import conforms, resolve_yes_no
from engine.evidence.normalize import recover
from engine.evidence.obligations import bind_one, separate
from engine.evidence.spans import operative
from engine.models.settings import require
from engine.retrieval.expansion import labels
from zhangheng.search import grams, risky

N = r"(?:\d+(?:[.．]\d+)?|[一二三四五六七八九十百千万两零〇]+)"

UNIT = r"(?:个?工作日|个?自然日|日历天|个?月|小时|分钟|日|天|周|年|万?元|亿元|学分|分|次|人|家|件|份|项|名|个|岁|倍|％|%|公里|米|公顷|亩|平方米)"

QUANTITY = re.compile(
    r"(?:不(?:得|应)?(?:低于|高于|超过|少于)|不少于|不满|满|至少|至多|最高|最低|超过)?"
    + N
    + r"(?:\s*"
    + UNIT
    + r"?(?:至|到|以上|[-—~～])\s*"
    + N
    + r")?\s*"
    + UNIT
    + r"(?:以下|以上|以内|之内|以内|左右|内|前|后)?"
)

TIME = re.compile("日|天|周|年|月|小时|分钟|当场|即时|立即")

MONEY = re.compile("元|币")

ACTOR = re.compile("部门|单位|公司|人员|机关|委员会|机构|局|处|中心|主管|办公室|负责人|政府|学校")

POLAR = re.compile("不得|不予|应当|必须|可以|禁止|不再|不能|不需|无需|严禁|允许")


def dimension(q):
    q = q.strip(" ，。?？")
    for pattern, name in [
        ("多久|时限|期限|何时|几天|几日|多少天|多少日|几点|多长时间|几个月|多少年", "TIME"),
        ("多少钱|多少元|金额|费用多少|罚款多少|罚多少", "MONEY"),
        ("比例|百分之|占比|百分比", "RATE"),
        ("谁|哪[个家一]?(部门|机构|单位)|何人", "SUBJECT"),
        ("是否|能否|可以吗|行吗|能不能|可不可以|是不是|需不需要", "POLAR"),
        ("多少|几个|几人|几次|几分|几份|几项|几名", "NUM"),
    ]:
        if re.search(pattern, q):
            return name
    return ""


def overlap(a, b):
    left = set(grams(normalize(a)))
    right = set(grams(normalize(b)))
    if not left:
        return 0.0
    return len(left & right) / math.sqrt(max(2, len(left)) * max(2, len(right)))


def split_shared(quote, doc, m, offset, topics):
    if len(topics) < 2 or len(topics) > 6:
        return None
    candidates = set()
    for x in QUANTITY.finditer(quote):
        category = (
            "TIME"
            if TIME.search(x[0])
            else "MONEY"
            if MONEY.search(x[0])
            else "RATE"
            if re.search("%|％", x[0])
            else "NUM"
        )
        candidates.add((x.start(), x.end(), category))
    for kind, a, b in m.get("ner", ()):
        if kind in ("SUBJECT", "TIME", "MONEY") and offset <= a < b <= offset + len(quote):
            candidates.add((a - offset, b - offset, kind))
    for x in re.finditer("[^，。；;！？、,]+", quote):
        for kind, pattern in [("POLAR", POLAR), ("SUBJECT", ACTOR)]:
            if pattern.search(x[0]) and len(x[0]) <= 38:
                candidates.add((x.start(), x.end(), kind))
        candidates.add((x.start(), x.end(), "TEXT"))
    options = []
    for topic in topics:
        kind = dimension(topic)
        opts = []
        for a, b, k in sorted(candidates):
            left, right = operative(quote, a, b)
            near = quote[max(left, a - 28) : min(right, b + 15)]
            score = overlap(topic, near)
            if k == "TEXT":
                if len(quote[a:b]) < 2 or score < 0.12 or kind:
                    continue
            elif not kind or not (k == kind or kind == "NUM" and k in ("TIME", "MONEY", "RATE")):
                continue
            if not conforms(topic, (doc, offset + a, offset + b)):
                continue
            opts.append((a, b, score + (0.3 if kind == k else 0)))
        if not opts:
            return None
        options.append(sorted(opts, key=lambda t: -t[2])[:8])

    # Monotonic clinical/administrative lists and questions. If the order
    # is ambiguous, do not assign the same numeral twice to fill a quota.
    @lru_cache(None)
    def solve(i, last):
        if i == len(options):
            return (0.0, ())
        choices = []
        for a, b, x in options[i]:
            if a < last:
                continue
            value = solve(i + 1, b)
            if value is not None:
                choices.append((value[0] + x, ((a, b),) + value[1]))
        return max(choices, key=lambda r: r[0]) if choices else None

    chosen = solve(0, 0)
    if not chosen:
        return None
    spans = chosen[1]
    return [quote[a:b] for a, b in spans]


def unpack(values, topics, rows, idx):
    if len(values) >= len(topics):
        return values
    merged = separate(values, topics, rows)
    if len(merged) == len(topics) and all(
        not dimension(k) or conforms(k, (dict(text=v), 0, len(v))) for k, v in zip(topics, merged)
    ):
        return merged
    for i, val in enumerate(values):
        if len(val) < 4:
            continue
        match = [d for d, t, _ in rows if val in t]
        if len(match) != 1 or match[0]["text"].count(val) != 1:
            continue
        d = match[0]
        a = d["text"].index(val)
        parts = split_shared(
            val, d, idx.meta.get(d["id"], {}), a, topics[i : i + 1 + len(topics) - len(values)]
        )
        if parts:
            return values[:i] + parts + values[i + 1 :]
    return values


def mobile_literal(v, rows):
    """Recover punctuation or formatting only with a unique original substring."""
    if not isinstance(v, str) or risky(v):
        return v
    label = re.match("^【[^】]*】", v)
    if label and not any(shown.startswith(label[0]) for _, _, shown in rows):
        return ""
    if label and not any(v in text for _, text, _ in rows):
        v = v[label.end() :]
    v = v.strip(' \r\n。；;“”"')
    v = recover(v, rows)
    if not v or any(v in text for _, text, _ in rows):
        return v

    def key(t):
        return re.sub(r'[\s，,：:；;。、（）()《》“”"【】]', "", t)

    n = key(v)
    if len(n) < 4:
        return v
    possible = set()
    for doc, text, _ in rows:
        value = key(text)
        if n not in value:
            continue
        offsets = [j for j, c in enumerate(text) if key(c)]
        a = value.index(n)
        b = a + len(n) - 1
        part = text[offsets[a] : offsets[b] + 1]
        if key(part) == n:
            possible.add(part)
    return possible.pop() if len(possible) == 1 else v


def candidates(topic, v, rows, q, idx):
    if not isinstance(v, str) or not v or risky(v):
        return []
    result = {}
    for rank, r in enumerate(rows):
        d, t, shown = r
        if v not in t:
            continue
        reason, hit = bind(topic, v, [r])
        if not hit:
            continue
        _, a, b = hit
        if contradicts(q, *hit) or neighbor_conflict(q, hit, rows):
            continue
        # Find distinct occurrences of the same verified literal within the same snippet.
        snippet = d["text"][a:b]
        text = d["text"]
        for pos in re.finditer(re.escape(snippet), text):
            i, j = pos.span()
            if (i, j) != (a, b):
                if text.count(t) != 1 or not (text.index(t) <= i < j <= text.index(t) + len(t)):
                    continue
                if re.search(
                    r"未|不|无|否|非|少于|超过|[0-9.一二三四五六七八九十]$", text[max(i - 2, 0) : i]
                ):
                    continue
                if re.match(r"[\d.]", text[j : j + 1]) or contradicts(q, d, i, j):
                    continue
            l, h = operative(text, i, j)
            phrase = text[l:h]
            ctx = labels(idx, d["id"])
            around = text[max(0, i - 48) : j + 48]
            score = (
                0.32 / (1 + rank * 0.38)
                + 1.23 * overlap(topic, phrase)
                + 0.91 * overlap(topic, around)
                + 0.64 * overlap(q, around)
            )
            if ctx == "" and idx.meta.get(d["id"]):
                m = idx.meta[d["id"]]
                score += 0.25 * overlap(q, " ".join(m.get("path_labels", [])[-2:]))
                for typ, lo, hi in m.get("ner", []):
                    if (
                        typ in ("SUBJECT", "EXCEPTION", "CONDITION")
                        and text[lo:hi] in q
                        and abs(lo - i) < 110
                    ):
                        score += 0.18
            if ctx:
                score += 1.18 * overlap(topic, ctx) + 0.45 * overlap(q, ctx)
            if conforms(topic, (d, i, j)):
                score += 0.14
            result[(d["id"], i, j)] = (score, (d, i, j))
    if not result:
        reason, hit = bind_one(topic, v, rows, q)
        if hit and any(
            hit[0]["id"] == d["id"] and d["text"][hit[1] : hit[2]] in t for d, t, _ in rows
        ):
            return [(0.0, hit)]
    return sorted(result.values(), key=lambda t: -t[0])[:8]


def joint(choices, idx=None):
    # Beam over distinct source offsets. A compatible shared row is preferred for repeated literals.
    beam = [(0.0, [])]
    for opts in choices:
        grown = []
        for score, path in beam:
            for unary, h in opts:
                d, a, b = h
                if any(od["id"] == d["id"] and (a, b) == (x, y) for od, x, y in path):
                    continue

                def relation(od, x, y):
                    i, j = od["id"], d["id"]
                    if i == j:
                        return 0.39 + 0.09 / (1 + abs(a - x) / 70)
                    if idx:
                        l = idx.context_index.info.get(i)
                        r = idx.context_index.info.get(j)
                        if l and r and l[:2] == r[:2]:
                            return 0.62
                    return 0.18 / (1 + max(0, abs(i - j) - 1) * 0.45) if abs(i - j) <= 6 else 0.0

                bonus = sum(relation(*prev) for prev in path)
                grown.append((score + unary + bonus, path + [h]))
        if not grown:
            return []
        beam = sorted(grown, key=lambda x: -x[0])[:24]
    return beam[0][1]


def resolve(s, rt, retry=True):
    task = rt.context.task
    idx = task.index
    if not s.get("payload"):
        if retry and s.get("flags", {}).get(0) == "invalid":
            return dict(pending=[0])
        return {}
    values, needs, rows = s["payload"]
    q = s["effective"]

    def stop(reason):
        task.log("拦截", reason)
        return dict(flags={0: "incomplete"}, bound={}, pending=[0] if retry else [])

    if not values:
        return stop("未获得可核验原文")
    vals = [mobile_literal(v, rows) for v in values]
    if not all(isinstance(v, str) and v for v in vals):
        return stop("空片段")
    if any(
        v
        in (
            "未给出",
            "未说明",
            "资料不足",
            "无依据",
            "无法确定",
            "未提供",
            "无答案",
            "未提及",
            "不详",
            "null",
        )
        for v in vals
    ):
        return dict(flags={0: "missing"}, pending=[], bound={})
    originals = list(vals)
    if getattr(task.model, "drop", "") != "shared":
        vals = unpack(vals, needs, rows, idx)
    if len(vals) < len(needs):
        return stop("问点缺少可独立定位的依据")
    if len(vals) > len(originals):
        task.log("共享证据", "同一原文明确覆盖多个问点，分别核对区间")
    matched = len(needs) == len(vals)
    topics = needs if matched else [q] * len(vals)
    choices = []
    for i, (topic, v) in enumerate(zip(topics, vals)):
        v = resolve_yes_no(topic, v, rows) if matched or len(vals) == 1 else v
        label = re.match("^【[^】]*】", values[i]) if len(vals) == len(values) else None
        subset = [r for r in rows if r[2].startswith(label[0])] if label else rows
        opts = candidates(topic, v, subset, q, idx)
        if not opts:
            return stop(f"第{i + 1}项未能绑定原文或存在条件冲突")
        choices.append(opts)
    hits = joint(choices, idx)
    if not hits:
        return stop("同一位置不能重复充当多个不同答案")
    for i, hit in enumerate(hits):
        d, a, b = hit
        fragment = d["text"][a:b]
        if (
            fragment in ("无", "不", "未", "否", "是")
            and d["text"].strip() != fragment
            and len(d["text"]) > 3
        ):
            return stop("孤立字不能表达完整结论")
        if re.search(r"(?:多少|几)\s*" + UNIT, q) and len(hits) == 1 and not re.search(N, fragment):
            return stop("数值未在原文中定位")
        if not conforms(topics[i], hit) and (matched or len(vals) == 1):
            # Table units may be defined in column labels, not in the cell.
            header = labels(idx, d["id"])
            if not header or not conforms(
                topics[i], (dict(text=header + " " + d["text"]), 0, len(header + " " + d["text"]))
            ):
                return stop(f"第{i + 1}项属性未通过")
        task.log("核查项", str(i + 1) + " → " + d["locator"] + " · " + d["text"][a:b][:48])
    p = s["projects"][0]
    arts = s["context"].get("articles", [])
    plan = [(p, topics[i] if matched else f"第{i + 1}项", arts) for i in range(len(hits))]
    patch = dict(
        bound=dict(enumerate(hits)),
        plan=plan,
        pools={i: s["pools"][0] for i in range(len(hits))},
        flags={i: "ok" for i in range(len(hits))},
        pending=[],
    )
    # Re-expanding every slot to its enclosing clause can collapse distinct
    # core offsets. Keep the original cores when two expansions coincide.
    windows = [(d["id"], *operative(d["text"], a, b)) for d, a, b in hits]
    for i, (d, a, b) in enumerate(hits):
        _, left, right = windows[i]
        if windows.count(windows[i]) > 1:
            left, right = a, b
        require(left <= a < b <= right, "字符边界变化")
        patch["bound"][i] = (d, left, right)
        task.log("原文边界", f"第{i + 1}项 · {d['locator']} · 核心 {a}–{b} · 交付 {left}–{right}")
    return patch
