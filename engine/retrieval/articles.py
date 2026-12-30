"Hybrid per-view retrieval. An explicit article is a filter, not a lexical hint."

import re
from collections import Counter

from engine.documents.articles import ART, article_ids
from engine.retrieval.passages import ASK, candidates, parts, weight
from zhangheng.search import compact


def topics(q):
    # Avoid turning a comma inside a condition, an article reference or a discourse cue into a task.
    groups = re.split(r"[?？;；]\s*|(?:另外|同时|以及|还有|并且)(?=.{3,})", q)
    out = []
    carry = ""
    for group in groups:
        group = group.strip("，,。　 ")
        if not group:
            continue
        seq = parts(group)
        if not seq or any(len(compact(ART.sub("", s))) < 3 or not ASK.search(s) for s in seq):
            seq = [group]
        for s in seq:
            if not compact(s):
                continue
            if len(compact(s)) <= 3 and not ASK.search(s):
                carry += s + "，"
                continue
            out.append(carry + s)
            carry = ""
    if carry and not out:
        out = [q]
    return out or [q]


def tasks(s):
    jobs = []
    for project in s["projects"]:
        for q in topics(s["effective"]):
            arts = article_ids(q)
            if not arts and len(s["context"]["articles"]) == 1:
                arts = s["context"]["articles"]
            jobs.append((project, q, arts))
    return jobs


def retrieve(s, index):
    outline = index.outline
    req = s["plan"]
    h = s["context"]["subject"]
    main = [(p, q) for p, q, a in req]
    extra = [(p, h + " " + q) for p, q, a in req] if h else []
    pools = candidates(index, main + extra)
    prev = list(dict.fromkeys(s["prev_ids"]))
    batch = {}
    for j, (p, q, arts) in enumerate(req):
        hits = pools[j]
        support = pools.get(j + len(req), [])
        if arts:
            allowed = []
            for a in arts:
                direct = outline.articles.get((p, a), [])
                if not direct:
                    allowed = []
                    break
                allowed.extend(direct)
            if len(allowed) > 12:
                ordered = sorted(allowed, key=lambda d: -weight(ART.sub("", q), d))
                allowed = ordered[:12]
            batch[j] = allowed
            continue
        scores = Counter()
        docs = {}

        def offer(d, score):
            if not d or d["project"] != p:
                return
            docs[d["id"]] = d
            scores[d["id"]] += score

        for r, d in enumerate(hits):
            offer(d, 1 / (r + 3))
        for r, d in enumerate(support):
            offer(d, 0.65 / (r + 3))
        # Previously cited text is a pointer to re-read, never an answer carried over.
        for uid in prev[:4]:
            d = index.lookup.get(uid)
            if d and d["project"] == p:
                offer(d, 0.095 if not h else 0.255)
                for k in (-1, 1):
                    offer(outline.neighbor(d, k), 0.05 if not h else 0.14)
        first = sorted(docs, key=lambda k: (-scores[k], k))
        for uid in first[:3]:
            d = docs[uid]
            outline_item = outline.by_id[uid][1]
            for k in (-1, 1):
                near = outline.neighbor(d, k)
                if near and (outline_item or near["title"] == d["title"]):
                    offer(near, 0.082 if outline_item else 0.055)
        batch[j] = [docs[uid] for uid in sorted(docs, key=lambda k: (-scores[k], k))[:12]]
    return batch
