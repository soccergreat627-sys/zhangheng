"Question-local parallel evidence pools. No shared mutable query state."

import re
from collections import Counter, defaultdict

from engine.documents.articles import ART, TURN, article_ids
from engine.graph.state import halt
from engine.memory.references import REFER, signal
from engine.retrieval import navigation
from engine.retrieval.passages import ASK, overlap, parts, snippet, weight
from zhangheng.dense import _QUERY_PREFIX
from zhangheng.search import canonical, compact

WH = re.compile(
    ASK.pattern
    + "|多[少大长高宽久快远晚贵]|咋|啥|为啥|哪儿|是否|能否|行不行|有没|要不要|得不|是不是|是不是|能不能|怎么|对不对|能.{0,6}吗|有.{0,8}吗|呢$"
)

BREAK = re.compile("([，,、；;。？！?!\n]|另外|还有|还想知道|以及|并且|同时)")

LEAD = re.compile(
    r"^(?:好的?|行|嗯|请问|请|麻烦|帮我|我想|再|能不能帮我|查一下|确认一下|看一下|说一下|问下|问一下|顺便|那就|接着|想问|想确认|想知道|另外|还有|一下|说说|给我|请教一下|[，,：: ])+"
)


def split(q):
    """Protect titles, decimal values and list qualifiers before locating interrogative boundaries."""
    q = q.strip(" ：:，,。?？!")
    # Reset context at question marks. A leading condition stays attached until a real demand.
    tokens = []
    last = 0
    stack = []
    pairs = {"“": "”", "（": "）", "(": ")", "《": "》", "「": "」"}
    for m in re.finditer(r"[（）()“”《》「」]|" + BREAK.pattern, q):
        c = m[0]
        if c in pairs:
            stack.append(pairs[c])
            continue
        if stack and stack[-1] == c:
            stack.pop()
            continue
        if stack or c in pairs.values():
            continue
        if (
            c == ","
            and m.start() > 0
            and q[m.start() - 1].isdigit()
            and re.match(r"\d{3}", q[m.end() :])
        ):
            continue
        t = q[last : m.start()].strip()
        last = m.end()
        if t:
            tokens.append((t, c))
    if q[last:].strip():
        tokens.append((q[last:].strip(), ""))
    out = []
    pending = []
    prefix = []

    def flush():
        if pending:
            phrase = "，".join(pending)
            if compact(phrase):
                out.append(phrase)
            pending.clear()

    for ix, (t, c) in enumerate(tokens):
        demand = WH.search(t)
        following = any(WH.search(z) for z, _ in tokens[ix + 1 :])
        if not demand and not signal(LEAD.sub("", t)) and following:
            continue
        if not demand and c == "、":
            prefix.append(t)
            continue
        if prefix:
            if demand and not re.search("分别|各自|各是|各为|依次|各要|各需", t):
                t = "、".join(prefix + [t])
            elif demand or not following:
                z = re.search("分别|各自|各是|各为|依次|各要|各需", t)
                tail = t[z.start() :] if z else ""
                start = "，".join(pending) + ("，" if pending else "")
                out.extend(start + x + tail for x in prefix)
            else:
                t = "、".join(prefix + [t])
            prefix.clear()
        if not demand and not following and out and len(signal(t)) <= 2 and not c:
            continue
        if not demand and c in ("；", ";", "？", "?", "。", "\n") and len(signal(t)) >= 3:
            pending.append(t)
            flush()
            continue
        pending.append(t)
        if demand or not following:
            flush()
    flush()
    if prefix:
        out.extend(prefix)
    flat = []
    for x in out:
        sub = [x] if re.search(r"[《（“「(]", x) else parts(x)
        multi = len(sub) > 1 and all(WH.search(z) and len(signal(z)) >= 2 for z in sub)
        flat.extend(sub if multi else [x])
    return list(dict.fromkeys(flat)) or [q]


def jobs(s):
    projects = s["projects"]
    focus = s["effective"]
    result = []
    scoped = {}
    if len(projects) > 1:
        positions = s["context"].get("paired", {})
        if set(positions) == set(projects):
            scoped = positions
    for p in projects:
        for q in split(scoped.get(p, focus)):
            art = article_ids(q)
            if not scoped and not art and len(s["context"]["articles"]) == 1:
                art = s["context"]["articles"]
            result.append((p, q, art))
    return result


def partition(s, rt):
    base = navigation.partition(s, rt)
    if base.get("direct") or navigation.MOVE.fullmatch(s["effective"]):
        return base
    plan = jobs(s)
    if not 1 <= len(plan) <= 8:
        return halt("每次可核查一至八项，请拆成几轮。", "clarify", "search")
    # Replace the preliminary plan trace with the actual routes.
    trace = rt.context.task.trace
    while trace and trace[-1]["tool"] in ("问点", "拆解检索视角"):
        trace.pop()
    rt.context.task.log("拆解检索视角", f"{len(plan)} 个问点，分别限定候选与取证范围")
    for p, q, a in plan:
        rt.context.task.log("问点", q[:120] + " · " + ("、".join(a) or "全文范围"))
    return dict(plan=plan, bound={}, pending=list(range(len(plan))), flags={}, direct=False)


def dense_batch(index, views):
    """A single ONNX batch per small group. Only rank vectors belonging to requested documents."""
    if not index.dense or not views:
        return {}
    import numpy as np

    enc = index.dense
    queries = list(dict.fromkeys(q for p, q in views))
    vectors = {}
    for i in range(0, len(queries), 6):
        keys = queries[i : i + 6]
        seq = [enc._tokenizer.encode(_QUERY_PREFIX + q.strip()).ids for q in keys]
        vectors.update(zip(keys, enc._embed(seq)))
    by = defaultdict(list)
    for p, q in views:
        by[p].append(q)
    out = {}
    for p, qs in by.items():
        mask = np.array([r["project"] == p for r in index.docs], dtype=bool)
        ix = np.flatnonzero(mask[enc._owners])
        owners = enc._owners[ix]
        ids = np.flatnonzero(mask)
        values = enc._vectors[ix] @ np.stack([vectors[q] for q in qs]).T
        for j, q in enumerate(qs):
            scores = np.full(len(index.docs), -np.inf, dtype=np.float32)
            np.maximum.at(scores, owners, values[:, j])
            out[p, q] = ids[np.argsort(-scores[ids], kind="stable")[:30]].tolist()
    return out


def pools(s, index):
    views = []
    routes = {}
    result = {}
    for i, (p, q, arts) in enumerate(s["plan"]):
        if arts:
            groups = [index.outline.articles.get((p, a), []) for a in arts]
            docs = sum(groups, []) if all(groups) else []
            if len(docs) > 12:
                docs = sorted(docs, key=lambda d: -weight(ART.sub("", q), d))[:12]
            result[i] = docs
            continue
        short = LEAD.sub("", TURN.sub("", q)).strip(" ，、：") or q
        hint = s["context"].get("subject", "")
        path = [(short, 1.0)]
        if hint and (REFER.search(short) or len(signal(short)) < 9):
            path.append((hint[-50:] + " " + short, 0.62 if len(signal(short)) >= 6 else 0.91))
        elif i and s["plan"][i - 1][0] == p and (REFER.search(short) or len(signal(short)) <= 5):
            path.append((s["plan"][i - 1][1][:28] + " " + short, 0.42))
        routes[i] = path
        views.extend((p, y) for y, _ in path)
    dense = dense_batch(index, list(dict.fromkeys(views)))
    for i, vs in routes.items():
        p, q, _ = s["plan"][i]
        score = Counter()
        for text, w in vs:
            ranks = [(1.26, dense.get((p, text), [])), (1.0, index.bm25(text, p)[:30])]
            key = canonical(text)
            if key != compact(text) and len(key) >= 2:
                ranks.append((0.53, index.bm25(key, p)[:22]))
            for factor, stream in ranks:
                for k, j in enumerate(stream):
                    score[j] += w * factor / (6 + k)
        combined = {j: v + 0.155 * weight(q, index.docs[j]) for j, v in score.items()}
        candidates = [index.docs[j] for j in sorted(combined, key=lambda j: (-combined[j], j))[:10]]
        finals = Counter()
        docs = {}

        def add(d, v):
            if d and d["project"] == p:
                finals[d["id"]] += v
                docs[d["id"]] = d

        for rank, d in enumerate(candidates):
            add(d, 1 / (rank + 3))
            if rank < 3:
                for offset in (-1, 1):
                    sibling = index.outline.neighbor(d, offset)
                    if sibling and (
                        sibling["title"] == d["title"] or index.outline.by_id[d["id"]][1]
                    ):
                        add(sibling, 0.064)
        for ident in s["prev_ids"][:4]:
            d = index.lookup.get(ident)
            if d and d["project"] == p:
                add(d, 0.18 if len(signal(q)) < 10 else 0.094)
                for offset in (-1, 1):
                    add(index.outline.neighbor(d, offset), 0.069)
        result[i] = [docs[k] for k in sorted(finals, key=lambda k: (-finals[k], k))[:10]]
    return {i: result[i] for i in range(len(s["plan"]))}


def gather(s, rt):
    if s["direct"]:
        return navigation.gather(s, rt)
    task = rt.context.task
    batch = pools(s, task.index)
    ids = dict.fromkeys(row[r]["id"] for r in range(12) for row in batch.values() if r < len(row))
    task.ranking.append(list(ids))
    task.log("分路检索", f"{len(ids)} 段 · 按文档限定范围，合并同轮编码")
    if not all(batch.values()):
        return halt("当前文件未找到对应条款或依据。", intent="search")
    return dict(pools=batch)


def window(d, q, cap):
    text = d["text"]
    if len(text) <= cap:
        return text
    # Choose a bounded contiguous paragraph window. Adjacent conditions keep their original order.
    key = canonical(q)
    spans = list(re.finditer(r"[^。！？；\n]+[。！？；\n]?", text))
    if not spans:
        return snippet(q, d, cap)
    best = max(spans, key=lambda m: overlap(key, compact(m[0])))
    if len(best[0]) > cap:
        pos = max(
            range(best.start(), best.end(), max(1, cap // 4)),
            key=lambda a: overlap(key, compact(text[a : a + cap])),
        )
        left = max(0, min(len(text) - cap, pos - 8))
    else:
        left = max(0, min(len(text) - cap, best.start() - (cap - len(best[0])) // 2))
    return text[left : left + cap]


def arrange(s, index, repair=False):
    bundles = {}
    tasks = []
    maps = []
    size = len(s["pending"])
    many = size > 1
    for j, i in enumerate(s["pending"], 1):
        p, q, arts = s["plan"][i]
        items = []
        seen = set()
        used = 0
        max_chars = (2250 if not many else 1200) if repair else (1320 if not many else 680)
        for rank, d in enumerate(s["pools"][i][: 9 if repair else (7 if not many else 5)]):
            cap = (470 if not many else 355) if rank == 0 or arts else (285 if not many else 196)
            if repair:
                cap = 535
            t = window(d, q, cap)
            if t in seen:
                continue
            if used + len(t) > max_chars and len(items) >= 2:
                continue
            seen.add(t)
            chapter, article = index.outline.by_id[d["id"]]
            title = article or d["title"].split(" / ")[-1]
            header = (
                ""
                if not title or title in ("正文", p) or t.startswith(title)
                else "【" + title[-26:] + "】"
            )
            items.append((d, t, header + t))
            used += len(t) + len(header)
        key = str(j)
        bundles[key] = [z[2] for z in items]
        tasks.append([key, q])
        maps.append(items)
    context = s["context"]
    obj = {"任务": tasks, "资料": bundles}
    if context.get("subject"):
        obj["前问线索"] = context["subject"]
    return obj, maps
