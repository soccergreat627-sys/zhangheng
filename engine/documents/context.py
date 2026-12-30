"Document routing with versioned memory and content contrast across visited files."

import re
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from math import log
from types import SimpleNamespace as NS

from engine.documents.articles import BOUND, TURN, history_frames, identify_names
from engine.memory import scope as scope_policy
from engine.memory.references import FIRST, OTHER
from engine.memory.scope import LINK, RESET
from engine.memory.titles import CHANGE, ORD, narrow
from engine.routing.signals import HERE_REF, MOVE
from zhangheng.search import compact


def normalize(t):
    return compact(unicodedata.normalize("NFKC", t))


def prepare(idx):
    """Attach read-only coordinates. No change to BM25, vectors or prior-version callers."""
    files = {}
    cells = defaultdict(lambda: defaultdict(list))
    for j, d in enumerate(idx.docs):
        name = d["project"]
        if name not in files:
            files[name] = [j, j + 1]
        if files[name][1] not in (j, j + 1):
            raise ValueError("文档不连续")
        files[name][1] = j + 1
        m = idx.meta.get(d["id"])
        if not m or not m["cell"]:
            continue
        table, row, col, w, root = m["cell"]
        key = (d["source"], table)
        cells[key][row].append(d["id"])
    index = {}
    for key, group in cells.items():
        # Header bands can span more than one column or more than one row.
        first = min(group)
        merged_labels = defaultdict(list)
        for ids in group.values():
            for i in ids:
                _, r, c, _, _ = idx.meta[i]["cell"]
                if c <= 2 and len(idx.lookup[i]["text"]) <= 42:
                    merged_labels[r, c].append(i)
        for row, ids in group.items():
            for i in ids:
                m = idx.meta[i]
                _, _, col, width, root = m["cell"]
                heads = []
                left = []
                for r in range(first, min(row, first + 3)):
                    for h in group.get(r, ()):
                        a, _, x, w, _ = idx.meta[h]["cell"]
                        if not (x <= col < x + w):
                            continue
                        text = idx.lookup[h]["text"]
                        if r == first or (
                            len(text) <= 16
                            and (w > 1 or any(idx.meta[t]["cell"][3] > 1 for t in group[first]))
                            and not re.search(r"\d", text)
                        ):
                            heads.append(h)
                for irow in set([row, root]):
                    for h in group.get(irow, ()):
                        x = idx.meta[h]["cell"][2]
                        if x < col and x <= 2 and len(idx.lookup[h]["text"]) <= 42:
                            left.append(h)
                        elif x == col and irow == root and root < row:
                            heads.append(h)
                for coord in m.get("merged_left", ()):
                    left.extend(merged_labels[tuple(coord)])
                index[i] = (key, row, tuple(dict.fromkeys(heads)), tuple(sorted(set(left))))
    idx.context_index = NS(files=files, cells=dict(cells), info=index)
    return idx


def project_postings(idx, p, term):
    lo, hi = idx.context_index.files[p]
    seq = idx.posts.get(term, ())
    start = bisect_left(seq, (lo,))
    end = bisect_left(seq, (hi,))
    return seq, start, end


def contrast(idx, text, files, hist):
    terms = sorted(scope_policy.keys(text))
    scores = {p: 0.0 for p in files}
    distinct = defaultdict(set)
    last = {p: set() for p in files}
    titles = {p: scope_policy.keys(p) for p in files}
    for f in hist:
        # Earlier accepted evidence is a routing hint only.
        if f.get("anchors"):
            last[f["project"]].update(scope_policy.keys(f.get("focus", "")))
    for term in terms:
        count = {}
        for p in files:
            _, a, b = project_postings(idx, p, term)
            if b > a or term in titles[p]:
                count[p] = b - a
        if len(count) != 1:
            continue
        p = next(iter(count))
        lo, hi = idx.context_index.files[p]
        w = 1 + min(2.0, log(1 + count[p] * 100 / (hi - lo)) * 0.52)
        if term in titles[p]:
            w += 2.5
        if term in last[p]:
            w += 0.48
        scores[p] += w
        distinct[p].add(term)
    order = sorted(files, key=scores.get, reverse=True)
    best, other = order[:2]
    return (
        best,
        scores[best] - scores[other],
        len(distinct[best]),
        scores[best] / (scores[other] + 1),
    )


def remember(s, rt):
    task = rt.context.task
    idx = task.index
    patch = scope_policy.remember(s, rt)
    if getattr(task.model, "drop", "") == "scope":
        return patch
    c = patch["context"]
    hist, n = history_frames(rt.context.store, s["sid"], idx.revision)
    if not hist or c.get("origin") == "clear":
        return patch
    names, rest, unknown = identify_names(s["question"], idx)
    files = list(dict.fromkeys(f["project"] for f in hist))
    if (
        names
        or unknown
        or len(files) < 2
        or any(rx.search(rest) for rx in [TURN, ORD, FIRST, OTHER, BOUND])
    ):
        return patch
    if re.search("原文|上一条|下一条|重答|上上轮|上一轮|对照|比较|清空|清除|忘掉", rest):
        return patch
    if HERE_REF.search(rest) and not MOVE.search(rest):
        return patch
    # Require agreement among several independent terms to override recency.
    target, delta, num, ratio = contrast(idx, rest, files, hist)
    cue = bool(
        MOVE.search(rest) or LINK.search(rest) or re.search("说回|说的|那部|刚问|回头|转回", rest)
    )
    clear = (
        delta >= (3 if cue else 8.3) and num >= (2 if cue else 4) and ratio >= (1.4 if cue else 2.0)
    )
    if scope_policy.contrast(rest, files):
        return patch
    # Recency wins unless an explicit return cue or multiple exclusive terms link to another file.
    if not cue and c.get("origin") == "return" and not clear and not CHANGE.search(rest):
        if target == hist[-1]["project"] or delta < 2:
            return narrow(hist[-1], rest, n, hist[-1])
    if clear and patch.get("projects") != [target]:
        prev = hist[-1]
        chosen = next(f for f in reversed(hist) if f["project"] == target)
        patch = narrow(chosen, rest, n, prev)
        c = patch["context"]
        patch["prev_ids"] = []
        if RESET.search(rest):
            c["subject"] = ""
        task.log("会话范围证据", f"已访问文件间有 {num} 个区分词组，回指第 {chosen['turn']} 轮")
    return patch
