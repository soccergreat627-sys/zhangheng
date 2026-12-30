from engine.evidence.exact import complete, support
from engine.evidence.quantities import repair
from engine.evidence.selection import unambiguous


def literals(values, axes, records):
    if not all(isinstance(x, str) and x for x in values):
        return values
    prepared = complete(values, axes, records)
    src = [support(x, records) for x in prepared]
    if len(axes) < 2 or len(axes) != len(src):
        return src
    candidates = repair(src, axes, records)
    if len(candidates) != len(src):
        return src
    # Local substitutions must be unambiguous within one original passage.
    for i, (v, u) in enumerate(zip(src, candidates)):
        if u == v:
            continue
        rows = [t for _, t, _ in records if v in t and u in t]
        if len(rows) != 1 or not unambiguous(axes[i], rows[0], u):
            return src
    return candidates
