"A one-passage, one-to-one quantity certificate. Never operate on unobserved units."

import re
from collections import Counter

from engine.evidence.exact import values_of
from engine.evidence.quantities import direction, family, want, words
from engine.evidence.selection import RX

BAD = re.compile(r"例外|除[了外]|另有|特殊|不含|不适用|仅限|以下情况|而非|不是|如果|除非|不予|拒绝")


def align(values, axes, records):
    n = len(axes)
    if not 2 <= n <= 5 or not n - 1 <= len(values) <= n:
        return values
    if not all(isinstance(a, str) and RX.fullmatch(a) for a in values):
        return values
    if len(set(values)) != len(values) or any(BAD.search(a) for a in axes):
        return values
    # The leaders and all supplied values must occur in a single, unique passage.
    rows = [t for _, t, _ in records if all(a in t for a in values)]
    if len(rows) != 1 or BAD.search(rows[0]):
        return values
    t = rows[0]
    by = []
    for clause in re.split("[,，；;。！？\n]", t):
        found = list(values_of(clause))
        if len(found) != 1 or len(list(RX.finditer(clause))) != 1:
            continue
        _, unit, m = found[0]
        if m.start() < 2 or re.search("[0-9＋+−-]", clause[: m.start()]):
            continue
        if re.search("[0-9]|至|到|[-—～]", clause[m.end() :]):
            continue
        by.append((m[0], unit, clause))
    if len(by) != n or len(set(v for v, u, c in by)) != n:
        return values
    if not set(values) <= {v for v, u, c in by}:
        return values
    qgrams = [words(a) for a in axes]
    cgrams = [words(c) for v, u, c in by]
    # Require an independent subject or predicate in each direction.
    fq = Counter(k for seq in qgrams for k in seq)
    fc = Counter(k for seq in cgrams for k in seq)
    chosen = []
    for a, kw in zip(axes, qgrams):
        cand = []
        for j, (v, u, c) in enumerate(by):
            if want(a) and family(u) != want(a):
                continue
            if direction(a) and direction(c) != direction(a):
                continue
            common = {k for k in kw & cgrams[j] if fq[k] == fc[k] == 1 and not re.search(r"\d", k)}
            if not any(
                len(k) >= 2
                and k
                not in ("多少", "金额", "比例", "共计", "数量", "达到", "上限", "下限", "分别")
                for k in common
            ):
                continue
            if len(values) < n and not (any(len(k) >= 3 for k in common) and want(a)):
                continue
            cand.append(v)
        if len(cand) != 1:
            return values
        chosen.append(cand[0])
    return chosen if len(set(chosen)) == n else values
