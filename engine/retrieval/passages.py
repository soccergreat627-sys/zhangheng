"Source-grounded span plan. No field vocabulary, corpus or answer lookup."

import re
from collections import Counter

from zhangheng.search import canonical, compact, grams

ASK = re.compile(
    "几|多少|多久|多长|多大|何|哪|谁|什么|怎么|可不可以|能不能|有没有|是否|能否|可否|吗|如何|有无|怎样|为啥|为何|多高|多远|第几"
)

LIST = re.compile(r"、|以及|还有|和|与|及(?!其|时|以上|以下)")

SUFFIX = re.compile("分别|各(?:是|为|有|要|需|多少|自)|依次|都(?:是|为|有|要|需)")


def parts(question):
    text = question.strip(" ，。？；,;?!！")
    chunks = [
        s.strip()
        for s in re.split(r"[，；;。？！?!\n]|(?<!\d),|,(?!\d)|另外|同时|并且|还请|还想知道", text)
        if s.strip()
    ]
    out = []
    prefix = []
    for i, t in enumerate(chunks):
        t = t.strip(" ：:、")
        if not compact(t):
            continue
        if not t:
            continue
        if (
            i + 1 == len(chunks)
            and out
            and re.fullmatch("分别是(?:什么|哪些|多少)|各是多少|分别为多少", t)
        ):
            out = [x + t for x in out]
            continue
        m = SUFFIX.search(t)
        items = [s.strip(" 的") for s in LIST.split(t[: m.start()] if m else t) if s.strip()]
        if len(items) > 1 and (
            m
            or (not ASK.search(t) and all(len(z) >= 3 for z in items))
            or all(ASK.search(z) for z in items)
            or (
                "、" in t
                and not ASK.search(items[0])
                and len(items[-1]) >= 2
                and i + 1 == len(chunks)
            )
        ):
            tail = t[m.start() :] if m else ""
            out.extend("".join(prefix) + x + tail for x in items)
            prefix = []
        elif (
            not ASK.search(t)
            and i + 1 < len(chunks)
            and any(ASK.search(u) for u in chunks[i + 1 :])
            and (
                not SUFFIX.search(chunks[-1])
                or t.startswith(("如果", "按照", "关于", "在", "针对", "根据", "对于", "就"))
            )
        ):
            # Keep leading context with the next complete clause.
            # A leading non-question is context, not a separate demand for evidence.
            # Preserve it in the original question. Avoid indexing low-content dialogue acts.
            if len(canonical(t)) >= 5 or re.search(r"[0-9]|如果|若|当|对|按|在", t):
                prefix.append(t + "，")
        else:
            out.append("".join(prefix) + t)
            prefix = []
    if prefix:
        out.append("".join(prefix).rstrip("，"))
    return list(dict.fromkeys(v for v in out if compact(v)))


def overlap(x, t):
    key = compact(x)
    if not key:
        return 0.0
    a = set(grams(key)) or set(key)
    return sum(s in t for s in a) / len(a)


def salient(text):
    # Match explicit numeric qualifiers as tokens, avoiding arbitrary numeric answer hints.
    return set(re.findall(r"(?<![\d.])\d+(?:\.\d+)?(?:%|年|月|日|级|岁|万|元)?", text))


def weight(q, d):
    head, body = compact(d["title"]), compact(d["text"])
    raw = compact(q)
    key = canonical(q)
    terms = salient(q)
    factor = 1 if not terms else 0.75 + 0.5 * len(terms & salient(d["text"])) / len(terms)
    return factor * max(overlap(raw, body), overlap(key, body), 0.63 * overlap(key, head + body))


def candidates(index, jobs):
    """Distinct recall per question. RRF on sparse, normalized sparse and dense."""
    streams = {}
    cache = {}

    def query(q, project):
        if q not in cache:
            cache[q] = index.dense.top(q, len(index.docs)) if index.dense else []
        ids = [i for i, _ in cache[q] if index.docs[i]["project"] == project][:32]
        scores = Counter()
        sparse = index.bm25(q, project)[:32]
        k = canonical(q)
        norm = index.bm25(k, project)[:24] if len(k) >= 2 and k != compact(q) else []
        for w, stream in ((1.3, ids), (1.0, sparse), (0.55, norm)):
            for rank, i in enumerate(stream):
                scores[i] += w / (6 + rank)
        return scores

    for n, (project, q) in enumerate(jobs):
        ranks = query(q, project)
        if (
            n
            and project == jobs[n - 1][0]
            and (len(canonical(q)) <= 4 or q.startswith(("其", "该", "还", "那", "又")))
        ):
            for i, v in query(jobs[n - 1][1][:12] + " " + q, project).items():
                ranks[i] += 0.28 * v
        scores = {i: v + 0.11 * weight(q, index.docs[i]) for i, v in ranks.items()}
        streams[n] = [index.docs[i] for i in sorted(scores, key=lambda i: (-scores[i], i))[:9]]
    return streams


def snippet(q, d, cap):
    t = d["text"]
    if len(t) <= cap:
        return t
    sections = list(re.finditer(r"[^。！？；\n]+[。！？；\n]?", t))
    if not sections:
        return t[:cap]
    centre = max(sections, key=lambda m: overlap(canonical(q), compact(m[0])))
    left = max(0, min(len(t) - cap, centre.start() - max(0, (cap - len(centre[0])) // 3)))
    return ("…" if left else "") + t[left : left + cap] + ("…" if left + cap < len(t) else "")
