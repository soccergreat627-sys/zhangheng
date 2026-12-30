"Grounded role and value alignment. Every emitted character must come from the same evidence span."

import re

from engine.evidence.normalization import norm
from zhangheng.search import compact


def evidence_occurrences(t, v):
    # NFKC matching with a reversible offset map. Block partial numbers, decimals and thousands.
    offsets = []
    buf = []
    for i, c in enumerate(t):
        piece = norm(c)
        buf.extend(piece)
        offsets.extend([i] * len(piece))
    s = "".join(buf)
    needle = norm(v)
    if not needle:
        return
    for m in re.finditer(re.escape(needle), s):
        a, b = m.span()
        if needle[0].isdigit() and re.search(r"\d(?:[.,])?$", s[:a]):
            continue
        if needle[-1].isdigit() and re.match(r"(?:\d|\.\d|,\d{3})", s[b:]):
            continue
        yield offsets[a], offsets[b - 1] + 1


def relation_strength(q, txt):
    a = compact(q)
    b = compact(txt)
    keys = {a[i : i + k] for k in (2, 3, 4) for i in range(len(a) - k + 1)}
    return sum(len(x) ** 2 for x in keys if x in b) / max(1, sum(len(x) ** 2 for x in keys))
