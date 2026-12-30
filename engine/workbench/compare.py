"Local passage comparison. A candidate is a textual resemblance, never a legal inference.\n\nThe workspace uses the same filtered snapshot and Unicode offsets as the reader.\nIt intentionally leaves the old API alone for reproducing earlier experiments."

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

from engine.workbench.library import (
    _VALUES,
    _align,
    _content,
    _diff,
    _fold,
    _integer,
    _sample,
    _terms,
)

_LABELS = {"section", "heading", "appendix"}

_OTHER = re.compile(r"[^\w]+")

_NUMERIC = re.compile(r"[\d零〇一二三四五六七八九十百千万亿年月日号页]+")

_UNPAIRED_PREVIEW = 4


def _body(entry):
    return _OTHER.sub("", _content(entry))


def _probe(entry):
    return _OTHER.sub("", _VALUES.sub("数", _content(entry)))


def _eligible(entry, title):
    if entry.kind in _LABELS or entry.body == title:
        return False
    if entry.kind == "cell":
        # A common amount, column name or row index alone is not evidence.
        return bool(entry.body and " / " in entry.headers)
    text = _body(entry)
    return len(text) >= 5 and _NUMERIC.fullmatch(text) is None


def _passes(x, y, dice):
    if x.kind == "cell" or y.kind == "cell":
        return x.kind == y.kind and _fold(x.headers) == _fold(y.headers)
    a, b = _probe(x), _probe(y)
    if a == b:
        return bool(a)
    if dice < 0.39 or min(len(a), len(b)) < 8:
        return False

    # A few shared formulaic phrases can dominate a bigram score, especially
    # in headings and lists. Require support from longer contiguous wording.
    # Numeric masks improve recall but the final overlap must also be
    # supported by words. E.g. two dates do not establish a common subject.
    def words(entry):
        return {
            token[p : p + 3] for token in _VALUES.split(_body(entry)) for p in range(len(token) - 2)
        }

    ta, tb = words(x), words(y)
    common = len(ta & tb)
    return common >= 4 and 2 * common >= 0.25 * (len(ta) + len(tb))


def _spans(a, b):
    if a == b:
        return [], [], 1.0
    if max(len(a), len(b)) <= 1400:
        return _diff(a, b)
    # Keep long repetitive paragraphs tractable while using exact text for
    # every displayed segment and counting Unicode code points, not UTF-16.
    matcher = SequenceMatcher(None, a, b, autojunk=True)
    left, right = [], []
    for op, i, j, k, l in matcher.get_opcodes():
        if op != "equal":
            if j > i:
                left.append([i, j])
            if l > k:
                right.append([k, l])
    return left, right, matcher.ratio()


def _pair(left, right):
    a, b = left["text"], right["text"]
    ls, rs, sim = _spans(a, b)
    return dict(
        left=left,
        right=right,
        left_spans=ls,
        right_spans=rs,
        status="same" if a == b else "changed",
        similarity=round(sim, 4),
    )


def _passage(lib, key, pos, entries, hit=False):
    row = lib._item(key, pos, hit, entries)
    # An indented item may carry a sanction or deadline but omit its subject.
    # Resolve only its actual article lead, never a guessed adjacent paragraph.
    if row["article"] and row["kind"] not in ("article", "cell"):
        for i in range(pos - 1, -1, -1):
            parent = entries[i]
            if parent.article != row["article"] or parent.kind in _LABELS:
                break
            if parent.kind == "article":
                row["lead"] = dict(id=parent.source["id"], text=parent.source["text"])
                break
    return row


def compare(lib, left, right, query="", limit=12, a=None, b=None, offset=0):
    """Auto-align two files or display a user-selected pair of original rows."""
    _integer(limit, "每页对照组数", 1, 40)
    _integer(offset, "偏移量")
    terms = _terms(query)
    ldoc, rdoc = lib._doc(left), lib._doc(right)
    out = dict(left=ldoc, right=rdoc, limit=limit, offset=offset)
    if a is not None or b is not None:
        if a is None or b is None or a == b or terms or offset:
            raise ValueError("请在两侧各选一个不同的原文片段，手选时不使用共同关键词或翻页")
        key_x, i = lib._locate(a)
        key_y, j = lib._locate(b)
        if key_x != left or key_y != right:
            raise ValueError("所选片段不属于对应文件，请重新选择")
        x = _passage(lib, left, i, lib._view(left)[0])
        y = _passage(lib, right, j, lib._view(right)[0])
        return dict(
            out,
            pairs=[_pair(x, y)],
            manual=True,
            sampled=False,
            total=1,
            same_count=int(x["text"] == y["text"]),
            unmatched_left=[],
            unmatched_right=[],
            left_hits=1,
            right_hits=1,
            left_candidates=1,
            right_candidates=1,
        )
    if left == right:
        raise ValueError("自动对照需要两份不同的文件。同一文件内可使用手选条文。")

    xs, ys = lib._view(left)[0], lib._view(right)[0]
    lx, ry = lib._hits(xs, terms), lib._hits(ys, terms)
    source, target = _fold(ldoc["title"]), _fold(rdoc["title"])
    la = [i for i in lx if _eligible(xs[i], source)]
    rb = [i for i in ry if _eligible(ys[i], target)]
    ls, rs = _sample(la), _sample(rb)

    # Repeated cells with indistinguishable headers cannot be matched safely.
    xl = Counter(_fold(xs[i].headers) for i in la if xs[i].kind == "cell")
    yr = Counter(_fold(ys[j].headers) for j in rb if ys[j].kind == "cell")

    def unique(entries, indices):
        return [
            i
            for i in indices
            if entries[i].kind != "cell"
            or xl[_fold(entries[i].headers)] == yr[_fold(entries[i].headers)] == 1
        ]

    anchored = []
    used_l, used_r = set(), set()
    if ls and rs:
        for i, j, score in _align(xs, ys, unique(xs, ls), unique(ys, rs)):
            if i is None or j is None or not _passes(xs[i], ys[j], score):
                continue
            anchored.append((i, j))
            used_l.add(i)
            used_r.add(j)
    same = sum(xs[i].source["text"] == ys[j].source["text"] for i, j in anchored)
    # Keep exact matches after all differences, even for punctuation changes.
    anchored.sort(key=lambda ij: xs[ij[0]].source["text"] == ys[ij[1]].source["text"])
    lrow = lambda i: _passage(lib, left, i, xs, bool(terms))
    rrow = lambda i: _passage(lib, right, i, ys, bool(terms))

    def preview(rows, used, get):
        result = []
        for pos in rows:
            if pos not in used:
                result.append(get(pos))
                if len(result) == _UNPAIRED_PREVIEW:
                    break
        return result

    return dict(
        out,
        manual=False,
        sampled=len(la) != len(ls) or len(rb) != len(rs),
        left_hits=len(lx),
        right_hits=len(ry),
        left_candidates=len(ls),
        right_candidates=len(rs),
        total=len(anchored),
        same_count=same,
        pairs=[_pair(lrow(i), rrow(j)) for i, j in anchored[offset : offset + limit]],
        unmatched_left=preview(ls, used_l, lrow),
        unmatched_right=preview(rs, used_r, rrow),
    )
