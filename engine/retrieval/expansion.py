"Read the table by intersection. Keep structural context separate from quotable evidence."

import re
import time
from collections import Counter, defaultdict
from math import log

from engine.documents.context import normalize, project_postings
from engine.evidence.obligations import demands
from engine.memory.scope import RESET
from engine.models.settings import require
from engine.retrieval.addresses import drop, project_line
from engine.retrieval.hybrid import window
from engine.retrieval.passages import weight
from engine.retrieval.planning import gather as original
from zhangheng.search import grams, risky


def labels(idx, i):
    item = idx.context_index.info.get(i)
    if not item:
        return ""
    return " ".join(idx.lookup[j]["text"][:42] for j in item[2] + item[3])


def table_votes(idx, p, q, pool, arts):
    """Score rows, then columns within each row. A matching header need not itself be in top k."""
    cx = idx.context_index
    if not cx.info:
        return []
    scores = Counter()
    scores_row = Counter()
    lo, hi = cx.files[p]
    norm = normalize(q)
    for term in sorted(set(grams(norm))):
        postings, a, b = project_postings(idx, p, term)
        if a == b or b - a > max(24, (hi - lo) * 0.32):
            continue
        w = 1 + min(5, log((hi - lo + 1) / (1 + b - a)))
        seen = set()
        for j, count in postings[a:b]:
            d = idx.docs[j]
            i = d["id"]
            info = cx.info.get(i)
            if not info or term not in normalize(d["text"]):
                continue
            scores[i] += w
            if info[:2] not in seen:
                scores_row[info[:2]] += w
            seen.add(info[:2])
    for k, d in enumerate(pool):
        info = cx.info.get(d["id"])
        if info:
            scores_row[info[:2]] += 6 / (1 + k * 0.24)
    ranked = []
    for (tab, row), score in scores_row.most_common(10):
        group = cx.cells[tab][row]
        for i in group:
            d = idx.lookup[i]
            if d["project"] != p or (arts and idx.outline.by_id[i][1] not in arts):
                continue
            _, _, heads, left = cx.info[i]
            # Multi-row header and stub are independent parts of the address.
            col = max([scores[h] for h in heads] or [0])
            rowname = max([scores[h] for h in left] or [0])
            value = (
                score + 0.70 * min(scores[i], 18) + 0.90 * min(col, 24) + 0.44 * min(rowname, 18)
            )
            if not heads and not left:
                value *= 0.72
            if value >= 5:
                ranked.append((value, i))
    ranked.sort(key=lambda kv: (-kv[0], kv[1]))
    return ranked


def gather(s, rt):
    t = rt.context.task
    idx = t.index
    res = original(s, rt)
    if s["direct"] or not s["context"].get("flexible") or res.get("status"):
        return res
    pool = res["pools"][0]
    p = s["projects"][0]
    q = s["effective"]
    arts = s["context"].get("articles", [])
    require(all(d["project"] == p for d in pool), "候选范围错误")
    mode = drop(rt)
    cx = idx.context_index
    cue = bool(re.search(r"表|行|列|清单|档次|等级|第.{1,4}项", q))
    tab = any(d["id"] in cx.info for d in pool[:8])
    start = time.perf_counter()
    extra = table_votes(idx, p, q, pool, arts) if mode != "grid" and (cue or tab) else []
    ids = [d["id"] for d in pool]
    if extra:
        # Interleave only substantial matches, reserve text clauses for mixed tasks.
        strong = sum(i in cx.info for i in ids[:6]) >= 3 or (cue and extra[0][0] >= 16)
        count = 7 if strong else 3
        add = [i for v, i in extra[:count] if v >= max(6, extra[0][0] * 0.52)]
        seq = (
            ids[:2] + add[:2] + ids[2:5] + add[2:] + ids[5:] if strong else ids[:6] + add + ids[6:]
        )
        ids = list(dict.fromkeys(seq))[:20]
        t.log("行列交点", f"{len(add)} 个行列联合候选", start)
    primary = [idx.lookup[i] for i in ids]
    selected = primary
    ranker = getattr(t.model, "ranker", None)
    if mode != "rank" and ranker and len(ids) > 1:
        start = time.perf_counter()
        k = min(12, len(ids))
        pairs = [
            (labels(idx, i) + " " + idx.lookup[i]["text"]).strip()
            if mode != "grid"
            else idx.lookup[i]["text"]
            for i in ids[:k]
        ]
        order = ranker.rank(s["question"], pairs)
        require(sorted(order) == list(range(k)), "交叉编码返回无效")
        selected = [primary[j] for j in order] + primary[k:]
        t.log("BERT 重排", f"交叉编码前 {k} 段，保留其余候选", start)
    t.ranking[-1] = [d["id"] for d in selected]
    return dict(pools={0: selected}, seed=[project_line(d) for d in primary])


def expand(s, rt):
    if not s["context"].get("flexible"):
        return {}
    idx = rt.context.task.index
    cx = idx.context_index
    graph = {}
    for d in s["pools"][0]:
        i = d["id"]
        m = idx.meta.get(i)
        linked = {}
        if m:
            for k in ("lead", "xref"):
                for j in m["links"][k][:1]:
                    linked[j] = k
            for j in m["links"]["path"][-1:]:
                if j != i and len(idx.lookup[j]["text"]) >= 18:
                    linked.setdefault(j, "parent")
            if i in cx.info and drop(rt) != "grid":
                tab, row, _, _ = cx.info[i]
                for j in cx.cells[tab][row]:
                    if i != j:
                        linked[j] = "row"
            for j in linked:
                require(idx.lookup[j]["source"] == d["source"], "上下文越过文件边界")
        graph[i] = linked
    return dict(edges=graph)


def bundle(s, rt, wide=False):
    task = rt.context.task
    idx = task.index
    cx = idx.context_index
    mode = drop(rt)
    q = s["effective"]
    c = s["context"]
    p = s["projects"][0]
    allowed = c.get("articles", [])
    needs = [
        n
        for n in demands(s["plan"])
        if not re.search(r"(?:那|这|上|前)一?(?:份|部|个文件|本)(?:里|中)?$", n)
    ]
    groups = {"文件": p}
    if not RESET.search(q) and (
        len(q) < 32 or re.search(r"刚才|这[个种份项]|那[个种份项]|[前后]者|其中|上面|同样|该", q)
    ):
        carry = c.get("carry", {})
        hint = carry.get("topic") or c.get("subject")
        if hint:
            groups["前问"] = hint[-62:]
    if len(needs) > 1:
        groups["至少逐项回答"] = len(needs)
    seq = s["pools"][0]
    budget = (1830 if wide else 1160) if len(s["plan"]) > 1 else (1320 if wide else 872)
    records = {}
    formats = {}
    rows = defaultdict(list)
    expanded = 0

    def offer(d, limit, why="seed"):
        nonlocal budget, expanded
        i = d["id"]
        if i in records or budget <= 0 or d["project"] != p:
            return
        if allowed and idx.outline.by_id[i][1] not in allowed:
            return
        m = idx.meta.get(i, {})
        text = d["text"]
        focus = (
            max([q] + [a for _, a, _ in s["plan"]], key=lambda part: weight(part, d))
            if len(text) > limit
            else q
        )
        chunk = window(d, focus, limit)
        if not chunk or chunk not in text or risky(chunk):
            return
        label = ""
        rowkey = None
        col = None
        if i in cx.info and mode != "grid":
            tab, r, header, left = cx.info[i]
            col = m["cell"][2]
            rowkey = tab, r
            names = [
                idx.lookup[h]["text"][:25]
                for h in header
                if h != i and idx.lookup[h]["text"] not in chunk
            ]
            label = "/".join(dict.fromkeys(names))[-38:]
        elif m:
            # Only structure that disambiguates this passage, not the entire ancestor stack.
            ancestors = [z for z in m["path_labels"] if z not in chunk and not risky(z)]
            if ancestors:
                label = ancestors[-1][-20:]
            if m["links"]["lead"] and len(chunk) < 90:
                a = idx.lookup[m["links"]["lead"][0]]["text"]
                if len(a) < 42 and a not in chunk:
                    label = a
        else:
            label = idx.outline.by_id[i][1] or ""
        if label and risky(label):
            label = ""
        cost = len(chunk) + len(label) + 3
        if cost > budget and len(records) >= 3:
            return
        prefix = "【" + label + "】" if label else ""
        records[i] = (d, chunk, prefix + chunk)
        formats[i] = (rowkey, col, prefix)
        if rowkey:
            rows[rowkey].append(i)
        budget -= cost
        if why != "seed":
            expanded += 1

    def include(d, r):
        i = d["id"]
        offer(d, (415 if wide else 330) if r < 3 else (250 if wide else 190))
        if i in cx.info and mode != "grid" and r < 5:
            info = cx.info[i]
            for j in info[3][:2]:
                offer(idx.lookup[j], 60, "row")
            if r < 3:
                for j, k in s["edges"][i].items():
                    if k == "row" and len(idx.lookup[j]["text"]) <= 55:
                        offer(idx.lookup[j], 60, "row")

    for r, d in enumerate(seq[:6]):
        include(d, r)
    for d in seq[:3]:
        for j, k in s["edges"][d["id"]].items():
            if k in ("lead", "xref") or (k == "parent" and len(d["text"]) < 52):
                offer(idx.lookup[j], 146, k)
    for r, d in enumerate(seq[6 : 16 if wide else 10], 6):
        include(d, r)
    # Same-row cells are serialized in source order, and remain distinct immutable records.
    out = []
    used = set()
    # Preserve the local reading order of contiguous non-table clauses.
    priority = {k: j for j, k in enumerate(records)}
    blocks = []
    for i in sorted(records):
        if blocks and blocks[-1][-1] + 1 == i and i not in cx.info and i - 1 not in cx.info:
            blocks[-1].append(i)
        else:
            blocks.append([i])
    blocks.sort(key=lambda block: min(priority[k] for k in block))
    for i in (j for block in blocks for j in block):
        d, chunk, shown = records[i]
        key, col, prefix = formats[i]
        if not key:
            out.append(shown)
            continue
        if key in used:
            continue
        used.add(key)
        out.append(
            "同行｜"
            + "｜".join(records[j][2] for j in sorted(rows[key], key=lambda j: (formats[j][1], j)))
        )
    groups["资料"] = {"原文": out}
    task.log(
        "证据组装", f"{len(records)} 个可引用位置，{len(used)} 个表格行，{expanded} 个关联位置"
    )
    local = getattr(task.model, "local", None)
    if getattr(local, "audit", None) is not None:
        local.audit.append(
            dict(
                seed=s["seed"],
                shown=[project_line(x[0]) for x in records.values()],
                linked=expanded,
                tagged=0,
                grid=len(used),
            )
        )
    return groups, list(records.values()), needs
